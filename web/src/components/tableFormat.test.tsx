// @vitest-environment jsdom
// Iceberg table format 3 (D198): a one-way choice, so the warning comes before the setting.
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api, type ModelSpec, type TableFormatInfo } from "@/api";
import { withoutMerge } from "@/pages/modelEdit";
import { TableFormatField } from "./TableFormat";

const INFO: TableFormatInfo = { warning: ["A table cannot go back."], tables: {}, now: null, athena_models: [] };

beforeEach(() => void vi.spyOn(api, "tableFormat").mockResolvedValue(INFO));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function field(value: 2 | 3) {
  const change = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TableFormatField domain="d" kind="model" name="card_transaction" value={value} onChange={change} />
    </QueryClientProvider>,
  );
  return change;
}
const select = () => screen.getByLabelText("Table format") as HTMLSelectElement;

test("format 3 is set only after the person ticks the warning", async () => {
  vi.mocked(api.tableFormat).mockResolvedValue({ ...INFO, athena_models: ["daily_mart"] });
  const change = field(2);
  expect(screen.queryByText("Format 3 cannot be undone")).toBeNull();
  fireEvent.change(select(), { target: { value: "3" } });
  expect(await screen.findByText("A table cannot go back.")).toBeTruthy();
  expect(screen.getByText(/daily_mart/)).toBeTruthy();
  expect(change).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText(/I asked the people who read this table/));
  expect(change).toHaveBeenCalledExactlyOnceWith(3);
});

test("going back to format 2 before the tick changes nothing", () => {
  const change = field(2);
  fireEvent.change(select(), { target: { value: "3" } });
  fireEvent.change(select(), { target: { value: "2" } });
  expect(screen.queryByText("Format 3 cannot be undone")).toBeNull();
  expect(change).not.toHaveBeenCalled();
});

test("without the warning there is nothing to tick", async () => {
  vi.mocked(api.tableFormat).mockRejectedValue(new Error("The server is away"));
  field(2);
  fireEvent.change(select(), { target: { value: "3" } });
  expect(await screen.findByText(/format 3 cannot be chosen now/)).toBeTruthy();
  expect(screen.queryByLabelText(/I asked the people/)).toBeNull();
});

test("the warning stays while format 3 is set, and format 2 can be chosen", async () => {
  const change = field(3);
  expect(await screen.findByText("A table cannot go back.")).toBeTruthy();
  expect(screen.queryByLabelText(/I asked the people/)).toBeNull();
  fireEvent.change(select(), { target: { value: "2" } });
  expect(change).toHaveBeenCalledExactlyOnceWith(2);
});

test("a table that is already in format 3 says that it stays there", async () => {
  vi.mocked(api.tableFormat).mockResolvedValue({ ...INFO, now: 3 });
  field(2);
  expect(await screen.findByText("This table is already in format 3")).toBeTruthy();
});

test("a load that does not merge takes format 3 away", () => {
  const spec = { inputs: [], load: { pattern: "merge", table_format: 3 } } as unknown as ModelSpec;
  expect(withoutMerge(spec).load?.table_format).toBe(2);
  const plain = { inputs: [], load: { pattern: "merge" } } as unknown as ModelSpec;
  expect(withoutMerge(plain)).toBe(plain);
});
