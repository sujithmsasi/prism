// @vitest-environment jsdom
// The change list (D187): the switch in the spec editor, and what each load changed on the Runs tab.
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api, type ChangeList, type ObjectSpec, type Run } from "@/api";
import { KeyAndBaseBadges } from "@/pages/ObjectPage";
import { ChangeListCard, changedColumns, ChangeListField } from "./ChangeList";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const spec = (over: Partial<ObjectSpec> = {}) =>
  ({ freshness_tier: "end_of_day", datalake: { history: "append", description: null }, base: {}, source: { connector: "file_csv" }, schema_change: "stop_and_flag", ...over }) as unknown as ObjectSpec;

test("the switch keeps the other datalake settings", () => {
  const change = vi.fn();
  const { rerender } = render(<ChangeListField spec={spec()} onChange={change} />);
  const box = screen.getByLabelText("Keep a change list") as HTMLInputElement;
  expect(box.checked).toBe(false);
  expect(screen.queryByText(/many times a day/)).toBeNull();
  fireEvent.click(box);
  expect(change.mock.calls[0][0].datalake).toEqual({ history: "append", description: null, change_list: true });
  rerender(<ChangeListField spec={spec({ freshness_tier: "intraday" })} onChange={change} />);
  expect(screen.getByText(/many times a day, so a change list is useful/)).toBeTruthy();
});

test("the badge says that a change list is kept", () => {
  render(<KeyAndBaseBadges spec={spec({ datalake: { history: "scd2", description: null, change_list: true } })} />);
  expect(screen.getByText("Change list")).toBeTruthy();
});

const table = (object: string, over = {}) => ({ object, table: object, all: false, new: 0, changed: 0, gone: 0, columns: [], ...over });
const load = (n: number, ...tables: ReturnType<typeof table>[]) => ({ batch_id: `b${n}`, time: `2026-12-${10 + n}T06:00:00+00:00`, tables });

const RUNS = [{ batch_id: "b2", file: "customer_2.json" }] as unknown as Run[];

function card(over: Partial<ChangeList>) {
  vi.spyOn(api, "changes").mockResolvedValue({ on: true, exists: true, engine: "local", days: 30, loads: [], total_loads: over.loads?.length ?? 0, ...over });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ChangeListCard domain="d" object="customer" engine="local" runs={RUNS} />
    </QueryClientProvider>,
  );
}

test("each load shows new, changed and gone keys with the columns, for child tables too", async () => {
  card({
    loads: [
      load(2, table("customer", { new: 1200, changed: 3, gone: 1, columns: [{ name: "status", rows: 3 }, { name: "tier", rows: 1 }] }), table("customer_phone", { gone: 2 })),
      load(1, table("customer", { all: true })),
    ],
  });
  const rows = within(await screen.findByRole("table", { name: "Change list" })).getAllByRole("row").slice(1);
  const cells = rows.map((r) => within(r).getAllByRole("cell").slice(1).map((c) => c.textContent));
  expect(cells).toEqual([
    ["customer_2.json", "customer", "1,200", "3", "1", "status (3), tier (1)"],
    ["", "customer_phone", "0", "0", "2", "—"],
    ["—", "customer", "—", "—", "—", "All rows may be new or changed"],
  ]);
});

test("a long list starts with ten loads", async () => {
  card({ on: false, loads: Array.from({ length: 12 }, (_, n) => load(n, table("customer", { new: 1 }))) });
  expect((await screen.findAllByRole("row")).length).toBe(11);
  expect(screen.getByText(/off now, so new loads do not add to it/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Show all 12 loads" }));
  expect(screen.getAllByRole("row").length).toBe(13);
});

test("an object that never had a change list shows no card", async () => {
  card({ on: false, exists: false });
  await vi.waitFor(() => expect(api.changes).toHaveBeenCalled());
  expect(screen.queryByText("Change list")).toBeNull();
});

test("a list that cannot be read says so", async () => {
  card({});
  cleanup();
  vi.spyOn(api, "changes").mockRejectedValue(new Error("The change list cannot be read"));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ChangeListCard domain="d" object="customer" engine="local" runs={RUNS} />
    </QueryClientProvider>,
  );
  expect((await screen.findByRole("alert")).textContent).toContain("cannot be read");
});

test("many changed columns are cut short", () => {
  expect(changedColumns(Array.from({ length: 7 }, (_, n) => ({ name: `c${n}`, rows: 1 })))).toBe("c0 (1), c1 (1), c2 (1), c3 (1), c4 (1) and 2 more");
});
