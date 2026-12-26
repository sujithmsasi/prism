import { QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Column, ObjectSpec, StandardsView } from "@/api";
import { ChildTablesCard } from "@/editor/ChildTables";
import { FoundToDatalake, neededInDatalake, stagingOnlyNote } from "@/editor/Datalake";
import { toggleKey } from "@/editor/model";
import { queryClient } from "@/queries";
import { StandardsSettingsPage } from "./StandardsSettings";

const col = (name: string, over: Partial<Column> = {}): Column => ({
  name, source: `$.${name}`, type: "string", required: false, pattern: null, time_zone_from: null, description: null, ...over,
});

const view = (batch = "batch_id"): StandardsView => ({
  editable: true,
  columns: [
    { id: "key_hash", name: "key_hash", standard_name: "key_hash", group: "key", type: "string", meaning: "One value made from the key columns.", layers: ["datalake", "base"], first: true, only: null, can_rename: false, earlier: [], used_in: [] },
    { id: "batch_id", name: batch, standard_name: "batch_id", group: "load", type: "string", meaning: "The load that brought this row.", layers: ["staging", "datalake", "base"], first: false, only: null, can_rename: true, earlier: [], used_in: [{ kind: "model", domain: "finance", name: "payouts" }] },
    { id: "is_current", name: "latest_row_indicator", standard_name: "latest_row_indicator", group: "history", type: "string", meaning: "Y for the latest version of a row.", layers: ["datalake", "base"], first: false, only: "history", can_rename: true, earlier: [], used_in: [] },
  ],
});

let puts: unknown[] = [];
let answer: () => Response;

beforeEach(() => {
  puts = [];
  answer = () => new Response(JSON.stringify(view("load_batch")), { status: 200 });
  queryClient.clear();
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "PUT") {
      puts.push(JSON.parse(String(init.body)));
      return answer();
    }
    return new Response(JSON.stringify(view()), { status: 200 });
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const page = () => render(<QueryClientProvider client={queryClient}><StandardsSettingsPage /></QueryClientProvider>);

test("the page lists the columns in table order, with the source columns between", async () => {
  page();
  const table = await screen.findByRole("table", { name: "Standard columns" });
  const rows = within(table).getAllByRole("row").map((r) => r.textContent ?? "");
  expect(rows[1]).toContain("key_hash");
  expect(rows[2]).toContain("The columns of your source come here");
  expect(rows[4]).toContain("Only in tables that keep history.");
  expect(screen.queryByLabelText("Name of key_hash")).toBeNull(); // its name is fixed
});

test("a new name is saved after the page says what it changes", async () => {
  page();
  fireEvent.change(await screen.findByLabelText("Name of batch_id"), { target: { value: "load_batch" } });
  expect(screen.getByText(/keeps its rows/)).toBeTruthy();
  expect(within(screen.getByRole("list", { name: "Uses the old name" })).getByText("Model payouts")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Save names" }));
  await waitFor(() => expect(puts).toEqual([{ values: { batch_id: "load_batch" } }]));
  expect(await screen.findByText("Names saved")).toBeTruthy();
  expect(screen.getByText("PRISM's own name is batch_id")).toBeTruthy();
});

test("a refused name shows why and keeps what was typed", async () => {
  answer = () => new Response(JSON.stringify({ detail: "Two standard columns cannot have the same name: key_hash" }), { status: 422 });
  page();
  fireEvent.change(await screen.findByLabelText("Name of batch_id"), { target: { value: "key_hash" } });
  fireEvent.click(screen.getByRole("button", { name: "Save names" }));
  expect((await screen.findByRole("alert")).textContent).toContain("cannot have the same name");
  expect((screen.getByLabelText("Name of batch_id") as HTMLInputElement).value).toBe("key_hash");
});

// The choice for each object ---------------------------------------------------------------------------------------

const spec = {
  object: "customer", key: ["id"], source: { system: "mdm", connector: "file_json", sequence_column: undefined },
  datalake: { history: "scd2", effective_date: "column", effective_date_column: "changed_at" },
  columns: [col("id"), col("changed_at"), col("legacy_a"), col("legacy_b", { staging_only: true })],
  child_tables: [{ name: "phone", path: "$.phone", description: null, key: ["uri"], columns: [col("uri"), col("number"), col("is_winner")] }],
} as unknown as ObjectSpec;

test("columns the datalake needs are named with a reason", () => {
  expect([...neededInDatalake(spec)]).toEqual([["id", "Part of the key"], ["changed_at", "Dates each version of a row"]]);
  expect(stagingOnlyNote(spec.columns)).toBe("1 of 4 columns stays in staging only");
  expect(stagingOnlyNote([col("a")])).toBeNull();
});

test("a column that becomes a key goes to the datalake again", () => {
  expect(toggleKey(spec, "legacy_b").columns[3].staging_only).toBe(false);
});

test("columns found in a long list change together, and needed ones stay", () => {
  const change = vi.fn();
  render(<FoundToDatalake columns={spec.columns} found={[0, 2, 3]} needed={neededInDatalake(spec)} onChange={change} />);
  fireEvent.click(screen.getByRole("button", { name: "Keep this one in staging only" }));
  expect(change.mock.calls[0][0].map((c: Column) => !!c.staging_only)).toEqual([false, false, true, true]);
  fireEvent.click(screen.getByRole("button", { name: "Send this one to the datalake" }));
  expect(change.mock.calls[1][0][3].staging_only).toBe(false);
});

test("a child table column can stay in staging, and its key cannot", () => {
  const change = vi.fn();
  render(<ChildTablesCard draft={spec} errors={[]} onChange={change} sensitivity={() => null} />);
  expect((screen.getByLabelText("phone column 1 to the datalake") as HTMLInputElement).disabled).toBe(true);
  fireEvent.click(screen.getByLabelText("phone column 3 to the datalake"));
  expect(change.mock.calls[0][0].child_tables[0].columns[2].staging_only).toBe(true);
});
