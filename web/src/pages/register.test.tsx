// @vitest-environment jsdom
// Table register and the latency fields (D183, D206).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import type { Register, RegisterTable } from "@/api";
import { SpeedFields, type SpeedValue } from "@/components/SpeedFields";
import { intervalText, speedLabel, splitInterval } from "@/format";
import { href, parseRoute } from "@/router";
import { emptySpec, ownSettings } from "./modelEdit";
import { filterTables, NO_FILTERS, RegisterPage, tableHref } from "./RegisterPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const STANDARDS = {
  end_of_day: { every: "1 day", allowed_delay: "4 hours", slowest: null },
  intraday: { every: "30 minutes", allowed_delay: "15 minutes", slowest: "1 hour" },
  near_real_time: { every: "5 minutes", allowed_delay: "5 minutes", slowest: "15 minutes" },
};

function wrap(node: ReactNode, routes: Record<string, unknown> = {}) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const hit = { "/api/freshness/standards": STANDARDS, ...routes }[String(input)];
    return hit ? new Response(JSON.stringify(hit), { status: 200 }) : new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

function table(over: Partial<RegisterTable>): RegisterTable {
  return {
    kind: "object", name: "payment", table: "fin_payment", layer: "datalake", system: "fin", owner: null, owner_from: null,
    speed: "end_of_day", every: "1 day", every_from: "standard", allowed_delay: "4 hours", allowed_delay_from: "standard",
    used_by: [], feeds: [], flags: [], day_check: null, ...over,
  };
}

const UNUSED = "The latency is Intraday, but no published master or mart uses this table.";
const TABLES = [
  table({ name: "transit", speed: "intraday", every: "30 minutes", flags: [{ code: "fast_unused", kind: "speed", message: UNUSED }] }),
  table({ name: "customer_address", kind: "child_table", parent: "customer", owner: "Customer team", owner_from: "domain" }),
  table({ name: "sales_mart", kind: "model", layer: "mart", system: null, speed: null, every: null, every_from: null, allowed_delay: null, allowed_delay_from: null, flags: [{ code: "no_speed", kind: "details", message: "No latency is set." }] }),
  table({ name: "txn", used_by: [{ model: "txn_base", layer: "base" }], feeds: [{ model: "sales_mart", layer: "mart" }] }),
];
const REGISTER: Register = {
  domain: "fin", domain_owner: null, tables: TABLES, draft_models: ["half_done"],
  summary: { tables: 4, speeds: { end_of_day: 2, intraday: 1, near_real_time: 0, not_set: 1 }, to_check_speed: 1, to_check_details: 1 },
};
const ROUTES = { "/api/domains/fin/register": REGISTER };

describe("table register", () => {
  it("lists every table with its speed, refresh and users (A3)", async () => {
    wrap(<RegisterPage domain="fin" />, ROUTES);
    const row = (await screen.findByRole("link", { name: "txn" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("1 day")).toBeTruthy();
    expect(within(row).getByText("sales_mart").closest("a")?.getAttribute("href")).toBe(href.model("fin", "sales_mart"));
    expect(within(row).getByText("txn_base")).toBeTruthy();
    expect(screen.getAllByRole("rowgroup")).toHaveLength(5); // the headings and 4 tables
    expect(screen.getByText(/Not listed, because it is not published yet: half_done/)).toBeTruthy();
    expect(screen.getByText("This domain has no named owner")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Export CSV/ }).getAttribute("href")).toBe("/api/domains/fin/register/export?format=csv");
    expect(screen.getByRole("link", { name: /Export JSON/ }).getAttribute("href")).toBe("/api/domains/fin/register/export?format=json");
  });

  it("filters to the speeds to check and says why (A4)", async () => {
    wrap(<RegisterPage domain="fin" />, ROUTES);
    fireEvent.change(await screen.findByRole("combobox", { name: "What to check" }), { target: { value: "speed" } });
    expect(screen.getAllByRole("rowgroup")).toHaveLength(2);
    expect(within(screen.getByRole("list", { name: "To check: transit" })).getByText(UNUSED)).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: "Search tables" }), { target: { value: "nothing" } });
    expect(screen.getByText("No tables match")).toBeTruthy();
  });

  it("says Latency, never Speed, and what it means (D206)", async () => {
    const { container } = wrap(<RegisterPage domain="fin" />, ROUTES);
    expect(await screen.findByRole("columnheader", { name: "Latency" })).toBeTruthy();
    expect(screen.getByText(/Latency means how soon new data reaches the table/)).toBeTruthy();
    expect(container.textContent).not.toMatch(/speed/i);
  });

  it("puts what to check below the table's own row, across every column (D206)", async () => {
    wrap(<RegisterPage domain="fin" />, ROUTES);
    const flag = (await screen.findByText(UNUSED)).closest("td") as HTMLTableCellElement;
    expect(flag.colSpan).toBe(screen.getAllByRole("columnheader").length);
    expect(within(flag.closest("tbody") as HTMLElement).getByRole("link", { name: "transit" })).toBeTruthy();
  });

  it("shows the last end of day check of each table (D204)", async () => {
    const checked = table({ name: "rates", day_check: { word: "same", date: "2026-12-23" } });
    wrap(<RegisterPage domain="fin" />, { "/api/domains/fin/register": { ...REGISTER, tables: [checked, ...TABLES] } });
    expect((await screen.findByText("2026-12-23")).closest("a")?.getAttribute("href")).toContain("fin");
    expect(screen.getAllByText("No check yet")).toHaveLength(TABLES.length);
  });

  it("marks only a time the table sets itself, and says where a child table comes from (D206)", async () => {
    const own = table({ name: "rates", every: "20 minutes", every_from: "spec" });
    wrap(<RegisterPage domain="fin" />, { "/api/domains/fin/register": { ...REGISTER, tables: [own, ...TABLES] } });
    const cell = (await screen.findByText("20 minutes")).closest("td") as HTMLElement;
    expect(within(cell).getByText("Own value")).toBeTruthy();
    expect(screen.getAllByText("Own value")).toHaveLength(2); // the cell and the note below the table
    expect(screen.queryByText("Standard")).toBeNull();
    expect(screen.getByText("Child table of customer")).toBeTruthy();
  });

  it("filters by layer, latency and text", () => {
    const names = (f: object) => filterTables(TABLES, { ...NO_FILTERS, ...f }).map((t) => t.name);
    expect(names({})).toHaveLength(4);
    expect(names({ layer: "mart" })).toEqual(["sales_mart"]);
    expect(names({ speed: "not_set" })).toEqual(["sales_mart"]);
    expect(names({ search: "customer TEAM" })).toEqual(["customer_address"]);
  });

  it("links a child table to its main object, and has its own address", () => {
    expect(tableHref("fin", TABLES[1])).toBe(href.object("fin", "customer"));
    expect(parseRoute(href.register("fin"))).toEqual({ page: "register", domain: "fin" });
  });
});

function Fields({ start, seen, allowUnset }: { start: SpeedValue; seen: (v: SpeedValue) => void; allowUnset?: boolean }) {
  const [value, setValue] = useState(start);
  return (
    <SpeedFields
      allowUnset={allowUnset}
      value={value}
      errors={[{ loc: ["refresh", "allowed_delay"], msg: "Too long" }]}
      onChange={(v) => {
        setValue(v);
        seen(v);
      }}
    />
  );
}

describe("speed fields", () => {
  it("sets a refresh, and goes back to the standard when the number is cleared (A5)", async () => {
    const seen = vi.fn();
    wrap(<Fields start={{ freshness_tier: "intraday", refresh: null }} seen={seen} />);
    expect(await screen.findByText("Leave it blank to use the standard: every 30 minutes.")).toBeTruthy();
    const every = screen.getByRole("spinbutton", { name: "Refresh every" });
    fireEvent.change(every, { target: { value: "20" } });
    expect(seen).toHaveBeenLastCalledWith({ freshness_tier: "intraday", refresh: { every: "20 minutes", allowed_delay: null } });
    fireEvent.change(screen.getByRole("combobox", { name: "Refresh every, unit" }), { target: { value: "hour" } });
    expect(seen).toHaveBeenLastCalledWith({ freshness_tier: "intraday", refresh: { every: "20 hours", allowed_delay: null } });
    fireEvent.change(every, { target: { value: "" } });
    expect(seen).toHaveBeenLastCalledWith({ freshness_tier: "intraday", refresh: null });
    expect(screen.getByText("Too long")).toBeTruthy();
  });

  it("keeps the saved unit when the number is cleared and typed again", async () => {
    const seen = vi.fn();
    wrap(<Fields start={{ freshness_tier: "end_of_day", refresh: { every: "1 month", allowed_delay: null } }} seen={seen} />);
    await screen.findByText("Leave it blank to use the standard: every 1 day.");
    const every = screen.getByRole("spinbutton", { name: "Refresh every" });
    fireEvent.change(every, { target: { value: "" } });
    fireEvent.change(every, { target: { value: "2" } });
    expect(seen).toHaveBeenLastCalledWith({ freshness_tier: "end_of_day", refresh: { every: "2 months", allowed_delay: null } });
  });

  it("clears the old refresh when the speed changes, and offers months for end of day", async () => {
    const seen = vi.fn();
    wrap(<Fields start={{ freshness_tier: "intraday", refresh: { every: "20 minutes", allowed_delay: null } }} seen={seen} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Latency" }), { target: { value: "end_of_day" } });
    expect(seen).toHaveBeenLastCalledWith({ freshness_tier: "end_of_day", refresh: null });
    const units = within(screen.getByRole("combobox", { name: "Refresh every, unit" })).getAllByRole("option").map((o) => o.textContent);
    expect(units).toEqual(["days", "weeks", "months"]);
    await waitFor(() => expect(screen.getByRole("spinbutton", { name: "Refresh every" }).getAttribute("placeholder")).toBe("1"));
  });

  it("lets a model have no speed yet, and shows no refresh then", () => {
    wrap(<Fields allowUnset start={{ freshness_tier: null }} seen={vi.fn()} />);
    expect((screen.getByRole("combobox", { name: "Latency" }) as HTMLSelectElement).selectedOptions[0].textContent).toBe("Not set");
    expect(screen.queryByRole("spinbutton")).toBeNull();
  });

  it("keeps the owner and speed when the agent or a suggestion redraws a model (A11)", () => {
    const mine = { ...emptySpec("fin"), owner: "Card team", freshness_tier: "intraday", refresh: { every: "20 minutes", allowed_delay: null } };
    const drafted = { ...emptySpec("fin"), description: "Drafted" };
    expect({ ...drafted, ...ownSettings(mine) }).toMatchObject({ description: "Drafted", owner: "Card team", freshness_tier: "intraday", refresh: { every: "20 minutes" } });
  });
});

describe("intervals", () => {
  it("reads and writes the text core keeps", () => {
    expect(splitInterval("1 month")).toEqual({ count: "1", unit: "month" });
    expect(splitInterval("soon")).toBeNull();
    expect(intervalText("1", "day")).toBe("1 day");
    expect(intervalText("030", "minute")).toBe("30 minutes");
    expect(speedLabel(null)).toBe("Not set");
  });
});
