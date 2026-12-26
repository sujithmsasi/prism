// @vitest-environment jsdom
// History in base and master tables (D214): the type of a master, Keep history, and what a save asks first.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import type { HistoryAbout, ModelSpec } from "@/api";
import { KeepHistory, MasterTypeField, ModelRows } from "@/components/KeepHistory";
import { FillHistory } from "@/components/FillHistory";
import { ReadChoice } from "@/components/LiveMart";
import { ModelDesigner } from "./ModelDesigner";
import { LoadForm } from "./ModelSteps";
import { emptySpec, keepsHistory, ownSettings, setHistory, setLayer, setMasterType, setVersions } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const base = (over: Partial<ModelSpec> = {}): ModelSpec => ({
  ...emptySpec("fin"), model: "payment_card", layer: "master", key: ["card_id"], inputs: [{ ref: "card", alias: "c", kind: "object" }],
  build: { mode: "sql", sql: "SELECT c.card_id, c.country, CAST(:business_date AS DATE) AS etl_business_date FROM c" }, history: "scd1", ...over,
});
const COLUMNS = [["card_id", "bigint"], ["country", "string"], ["changed_on", "date"], ["etl_business_date", "date"]]
  .map(([name, type]) => ({ name, type, description: null }));
const ABOUT: HistoryAbout = { readers: [], keeps: false, rows: 0, old: 0, not_for: ["etl_business_date"] };

/** Answers each call by its path. Returns the calls that were made. */
function server(routes: Record<string, unknown>) {
  const calls: { method: string; url: string; body: Record<string, unknown> | null }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ method: init?.method ?? "GET", url, body: init?.body ? JSON.parse(String(init.body)) : null });
    const path = Object.keys(routes).filter((r) => url.split("?")[0].endsWith(r)).sort((a, b) => b.length - a.length)[0];
    return new Response(JSON.stringify(path ? routes[path] : []), { status: 200 });
  });
  return calls;
}

const wrap = (node: React.ReactNode) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);

let now: ModelSpec;
function Page({ start }: { start: ModelSpec }) {
  const [spec, setSpec] = useState(start);
  now = spec;
  return (
    <>
      <MasterTypeField spec={spec} setSpec={setSpec} />
      <LoadForm spec={spec} setSpec={setSpec} />
      <KeepHistory domain="fin" spec={spec} setSpec={setSpec} columns={COLUMNS} />
    </>
  );
}

const choose = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const keep = () => screen.queryByRole("checkbox", { name: "Keep history" }) as HTMLInputElement | null;

describe("the type of a master decides about history", () => {
  it("offers no history to a gold master, fixes it for a transaction master, and gives the choice to a component master", async () => {
    server({ "/keep-history": ABOUT });
    wrap(<Page start={base()} />);
    expect(keep()).toBeNull(); // no type yet
    choose("Type of master", "gold");
    expect(keep()).toBeNull();
    choose("Type of master", "transaction");
    expect(keep()!.checked && keep()!.disabled).toBe(true);
    expect(now).toMatchObject({ history: "scd2", load: { pattern: "merge", change_detection: "record_hash", delete_missing: true } });
    expect((screen.getByLabelText("Load pattern") as HTMLSelectElement).disabled).toBe(true);
    choose("Type of master", "gold");
    expect(now.history).toBe("scd1");
    choose("Type of master", "component");
    expect(keep()!.checked || keep()!.disabled).toBe(false);
    choose("Type of master", "transaction");
    choose("Type of master", "component"); // off at first, also after a look at another type
    expect(keep()!.checked).toBe(false);
    const saved = setMasterType(base(), "transaction");
    expect(setMasterType(saved, "component", true).history).toBe("scd2"); // the table has old versions
  });

  it("keeps history in a new base table as standard, and changes no table that is there already", () => {
    expect(setLayer(base(), "base", true)).toMatchObject({ history: "scd2", master_type: null, load: { pattern: "merge", delete_missing: true } });
    expect(setLayer(base(), "master", true).history).toBe("scd1");
    expect(setLayer(setLayer(base(), "base", true), "mart", true)).toMatchObject({ history: "scd1", versions: null });
    expect(setLayer(base({ layer: "base" }), "base").history).toBe("scd1");
  });

  it("has a choice for a base table, and none for a mart", () => {
    server({ "/keep-history": ABOUT });
    wrap(<Page start={base({ layer: "base" })} />);
    expect(screen.queryByLabelText("Type of master")).toBeNull();
    expect(keep()!.checked).toBe(false);
    cleanup();
    wrap(<Page start={base({ layer: "mart" })} />);
    expect(keep()).toBeNull();
  });

  it("follows the layer, and keeps its settings when the agent builds the SQL again", () => {
    const spec = setVersions(setMasterType(base(), "transaction"), { not_for: ["country"] });
    expect(setLayer(spec, "mart")).toMatchObject({ layer: "mart", master_type: null, history: "scd1", versions: null });
    expect(setLayer(spec, "master")).toMatchObject({ master_type: "transaction", history: "scd2" });
    expect(ownSettings(spec)).toMatchObject({ master_type: "transaction", history: "scd2", versions: { not_for: ["country"] }, load: { pattern: "merge" } });
    expect(ownSettings(base())).not.toHaveProperty("load");
  });
});

describe("what starts a version", () => {
  it("leaves out the columns with another value in each run, once history is turned on", async () => {
    const calls = server({ "/keep-history": ABOUT });
    wrap(<Page start={base({ layer: "base" })} />);
    await waitFor(() => expect(calls.length).toBe(1));
    await new Promise((r) => setTimeout(r));
    fireEvent.click(keep()!);
    expect(now.versions).toEqual({ not_for: ["etl_business_date"] });
    fireEvent.click(screen.getByRole("checkbox", { name: "etl_business_date" }));
    expect(now.versions).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Leave it out" }));
    expect(now.versions).toEqual({ not_for: ["etl_business_date"] });
    expect(screen.queryByRole("checkbox", { name: "card_id" })).toBeNull(); // another key is another row
  });

  it("leaves these columns out by itself in a new base table, and a person can put one back", async () => {
    server({ "/keep-history": ABOUT });
    const leftOut = { current: new Set<string>() };
    function New() {
      const [spec, setSpec] = useState(setLayer(base(), "base", true));
      now = spec;
      return <KeepHistory domain="fin" spec={spec} setSpec={setSpec} columns={COLUMNS} leftOut={leftOut} />;
    }
    wrap(<New />);
    expect(keep()!.checked).toBe(true);
    await waitFor(() => expect(now.versions).toEqual({ not_for: ["etl_business_date"] }));
    fireEvent.click(screen.getByRole("checkbox", { name: "etl_business_date" }));
    expect(now.versions).toBeNull();
    expect(await screen.findByRole("button", { name: "Leave it out" })).toBeTruthy();
    expect(now.versions).toBeNull();
    fireEvent.click(keep()!);
    expect(now).toMatchObject({ history: "scd1", versions: null });
  });

  it("does not leave out again what a person put back, after another step of the designer", async () => {
    server({ "/keep-history": ABOUT });
    const leftOut = { current: new Set<string>() };
    function New({ open }: { open: boolean }) {
      const [spec, setSpec] = useState(setLayer(base(), "base", true));
      now = spec;
      return open ? <KeepHistory domain="fin" spec={spec} setSpec={setSpec} columns={COLUMNS} leftOut={leftOut} /> : null;
    }
    const client = new QueryClient();
    const page = (open: boolean) => <QueryClientProvider client={client}><New open={open} /></QueryClientProvider>;
    const { rerender } = render(page(true));
    await waitFor(() => expect(now.versions).toEqual({ not_for: ["etl_business_date"] }));
    fireEvent.click(screen.getByRole("checkbox", { name: "etl_business_date" }));
    rerender(page(false));
    rerender(page(true));
    expect(await screen.findByRole("button", { name: "Leave it out" })).toBeTruthy();
    expect(now.versions).toBeNull();
  });

  it("asks about a column that the day of the run has a part in", async () => {
    server({ "/keep-history": { ...ABOUT, not_for: [], maybe: ["country"] } });
    wrap(<Page start={setHistory(base({ layer: "base" }), true)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start no version for it" }));
    expect(now.versions).toEqual({ not_for: ["country"] });
    expect(screen.queryByRole("button", { name: "Start no version for it" })).toBeNull();
  });

  it("writes only what differs from the defaults", () => {
    const spec = setHistory(base({ layer: "base" }), true);
    expect(spec.versions ?? null).toBeNull();
    const dated = setVersions(spec, { starts: "changed_on", new_logic: "new_version" });
    expect(dated.versions).toEqual({ starts: "changed_on", new_logic: "new_version" });
    expect(setVersions(dated, { starts: "run", new_logic: "correct" }).versions).toBeNull();
    expect(keepsHistory(setHistory(dated, false))).toBe(false);
  });

  it("offers only dates and times as the start", () => {
    server({ "/keep-history": ABOUT });
    wrap(<Page start={setHistory(base({ layer: "base" }), true)} />);
    const options = within(screen.getByLabelText("A version starts at")).getAllByRole("option").map((o) => (o as HTMLOptionElement).value);
    expect(options).toEqual(["run", "changed_on", "etl_business_date"]);
  });
});

describe("reading a table with history", () => {
  it("can read every version of a model that keeps them", () => {
    let spec = base({ inputs: [{ ref: "card_history", alias: "h", kind: "model" }] });
    const draw = (hasVersions: boolean) => wrap(<ReadChoice spec={spec} index={0} setSpec={(s) => { spec = s; }} hasVersions={hasVersions} />);
    draw(false);
    expect(screen.queryByRole("combobox")).toBeNull();
    cleanup();
    draw(true);
    choose("How to read card_history", "history");
    expect(spec.inputs[0].read).toBe("history");
  });

  it("shows the latest rows, and all versions of one row", async () => {
    const calls = server({ "/versions-of-row": { columns: ["card_id", "country", "latest_row_indicator"], history: ["latest_row_indicator"], rows: [
      { card_id: 1, country: "US", latest_row_indicator: "Y" }, { card_id: 1, country: "IN", latest_row_indicator: "N" }] } });
    const data = { table: "master.payment_card", columns: ["card_id", "country", "key_hash"], total: 1, old_versions: 1, rows: [{ card_id: 1, country: "US", key_hash: "k1" }] };
    wrap(<ModelRows domain="fin" spec={base()} data={data} engine="local" />);
    expect(screen.getByText("1 latest row, 1 old version")).toBeTruthy();
    choose("Show all versions of", "k1");
    expect(await screen.findByText("IN")).toBeTruthy();
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["card_id", "latest_row_indicator", "country"]);
    expect(calls[0].url).toContain("key_hash=k1");
    cleanup();
    wrap(<ModelRows domain="fin" spec={base()} data={{ ...data, old_versions: null }} engine="local" />);
    expect(screen.queryByLabelText("Show all versions of")).toBeNull();
  });
});

describe("turning history on for a table with rows", () => {
  const saved = base({ layer: "base", versions: null });
  const detail = { spec: saved, status: "draft", runs: [], columns: [], target_columns: COLUMNS, sql: "", tests: [], has_published: false };

  function open(about: HistoryAbout) {
    const calls = server({
      "/keep-history": about, "/models/payment_card": detail, "/models/inputs": { objects: [], models: [] },
      "/models/preview": { ok: true, errors: [], error: null, tests: [], rows: [], columns: [], target_columns: COLUMNS, row_count: 0 },
    });
    wrap(<ModelDesigner domain="fin" model="payment_card" />);
    return calls;
  }
  const saves = (calls: ReturnType<typeof server>) => calls.filter((c) => c.method === "PUT");

  it("asks first, and names the readers", async () => {
    const calls = open({ ...ABOUT, rows: 1200, readers: ["card_report"] });
    await waitFor(() => expect(keep()).not.toBeNull());
    fireEvent.click(keep()!);
    fireEvent.click(screen.getAllByRole("button", { name: "Save draft" })[0]);
    const box = await screen.findByRole("dialog");
    expect(box.textContent).toContain("1,200 rows");
    expect(box.textContent).toContain("card_report reads this table");
    expect(box.textContent).toContain("outside PRISM");
    expect(saves(calls)).toHaveLength(0);
    fireEvent.click(within(box).getByRole("button", { name: "Keep history and save" }));
    await waitFor(() => expect(saves(calls)).toHaveLength(1));
    expect(saves(calls)[0].body).toMatchObject({ keep_versions: true, spec: { history: "scd2" } });
  });

  it("does not ask for a table without rows", async () => {
    const calls = open(ABOUT);
    await waitFor(() => expect(keep()).not.toBeNull());
    fireEvent.click(keep()!);
    fireEvent.click(screen.getAllByRole("button", { name: "Save draft" })[0]);
    await waitFor(() => expect(saves(calls)).toHaveLength(1));
    expect(saves(calls)[0].body).not.toHaveProperty("keep_versions");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("filling the past", () => {
  const PLAN = { why: null, earliest: "2026-11-02", first: "2026-11-02", every: "day", builds: 40, seconds: 300, engine: "local", notes: [], first_build: "2026-11-02", every_day: false };
  const shown = (over: Partial<Parameters<typeof FillHistory>[0]> = {}) =>
    wrap(<FillHistory domain="fin" model="payment_card" engine="local" oldVersions={0} onDone={() => {}} {...over} />);

  it("shows the number of builds and the time first, then how far it is, and tells the page at the end", async () => {
    // A17
    const routes: Record<string, unknown> = { "/fill-history": PLAN, "/progress": { running: null } };
    const calls = server(routes);
    const done = vi.fn();
    shown({ onDone: done });
    expect(calls.some((c) => c.url.includes("/fill-history?"))).toBe(false); // the datalake is read only when a person asks
    fireEvent.click(screen.getByRole("button", { name: "Fill history" }));
    await screen.findByText("40 builds");
    expect(screen.getByText(/about 5 minutes/)).toBeTruthy();
    expect((screen.getByLabelText("First day") as HTMLInputElement).value).toBe("2026-11-02");
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    routes["/fill-history"] = { ...PLAN, every: "month", builds: 3, first_build: "2026-11-30", every_day: true };
    expect(screen.getByText(/Days without a change in the datalake are left out/)).toBeTruthy();
    choose("Build the rows of", "month");
    const go = await screen.findByRole("button", { name: "Start 3 builds" });
    await waitFor(() => expect((go as HTMLButtonElement).disabled).toBe(false));
    expect(screen.getByText(/The first build is for 2026-11-30. The model uses a value of the run/)).toBeTruthy();
    routes["/progress"] = { running: { done: 1, builds: 3, day: "2026-11-30", stopping: false } };
    fireEvent.click(go);
    await screen.findByText(/build 2 of 3 \(2026-11-30\)/);
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ engine: "local", first: null, every: "month" });
    expect(done).not.toHaveBeenCalled();
    routes["/progress"] = { running: null };
    await waitFor(() => expect(done).toHaveBeenCalledTimes(1), { timeout: 4000 });
  });

  it("says why it cannot, and is not there when the table has old versions", async () => {
    server({ "/fill-history": { ...PLAN, builds: 0, why: "card uses the clock (now()), so each past day would get the date of today." }, "/progress": { running: null } });
    shown();
    fireEvent.click(screen.getByRole("button", { name: "Fill history" }));
    await screen.findByText(/uses the clock/);
    expect((screen.getByRole("button", { name: "Start" }) as HTMLButtonElement).disabled).toBe(true);
    cleanup();
    shown({ oldVersions: 5 });
    expect(screen.queryByText("The past of this table")).toBeNull();
  });

  it("can be stopped", async () => {
    const calls = server({ "/progress": { running: { done: 0, builds: 3, day: "2026-11-02", stopping: false } } });
    shown();
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });
});
