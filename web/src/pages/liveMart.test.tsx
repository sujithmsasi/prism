// @vitest-environment jsdom
// A live mart (D211): making one from a master (A2), and what its page says (A10).
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { api, type LiveAbout, type ModelDetail, type ModelSpec } from "../api";
import { LiveBanner, LiveMartRuns, MakeLiveMart, ReadChoice } from "@/components/LiveMart";
import { LoadForm } from "./ModelSteps";
import { emptySpec } from "./modelEdit";

const COLUMNS = [
  { name: "merchant_account", type: "string" }, { name: "total_signed_amount", type: "decimal(38,2)" },
  { name: "transactions", type: "bigint" }, { name: "card_schemes", type: "string" }, { name: "etl_business_date", type: "date" },
];

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.location.hash = "";
});

const wrap = (node: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>);
const tick = (name: string, group: string) => fireEvent.click(within(screen.getByRole("group", { name: group })).getByLabelText(name));

function open() {
  const made = vi.spyOn(api, "makeLiveMart").mockResolvedValue({ spec: { model: "merchant_activity_live" } } as ModelDetail);
  wrap(<MakeLiveMart domain="d" model="merchant_activity" keyColumns={["merchant_account"]} columns={COLUMNS} />);
  fireEvent.click(screen.getByRole("button", { name: "Make a live mart" }));
  return made;
}

it("makes the draft from the ticked values and opens it", async () => {
  const made = open();
  const go = screen.getByRole("button", { name: "Make the draft" }) as HTMLButtonElement;
  expect(go.disabled).toBe(true); // no value is ticked yet
  tick("total_signed_amount", "Values");
  tick("transactions", "Values");
  fireEvent.change(screen.getByLabelText("Only these rows"), { target: { value: "transactions > 0" } });
  fireEvent.click(go);
  await waitFor(() => expect(made).toHaveBeenCalledWith("d", "merchant_activity", {
    name: "merchant_activity_live", key: ["merchant_account"], values: ["total_signed_amount", "transactions"], where: "transactions > 0",
  }));
  await waitFor(() => expect(window.location.hash).toBe("#/models/d/merchant_activity_live"));
});

it("does not offer the key or the business date as a value", () => {
  open();
  const values = within(screen.getByRole("group", { name: "Values" }));
  expect(values.queryByLabelText("merchant_account")).toBeNull();
  expect(values.queryByLabelText("etl_business_date")).toBeNull();
});

it("says that the values are added up when a key column is left out", () => {
  open();
  expect(screen.queryByText(/added up/)).toBeNull();
  tick("card_schemes", "One row for each");
  expect(screen.queryByText(/added up/)).toBeNull();
  tick("merchant_account", "One row for each");
  expect(screen.getByText("The values are added up")).toBeTruthy();
});

it("warns about more than ten values, and shows why PRISM refuses", async () => {
  const many = Array.from({ length: 11 }, (_, n) => ({ name: `amount_${n}`, type: "decimal(18,2)" }));
  vi.spyOn(api, "makeLiveMart").mockRejectedValue(new Error("409: PRISM cannot read wide live. It adds rows on each run."));
  wrap(<MakeLiveMart domain="d" model="wide" keyColumns={["id"]} columns={[{ name: "id", type: "string" }, ...many]} />);
  fireEvent.click(screen.getByRole("button", { name: "Make a live mart" }));
  many.forEach((c) => tick(c.name, "Values"));
  expect(screen.getByText(/11 values are many/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Make the draft" }));
  expect(await screen.findByText(/It adds rows on each run/)).toBeTruthy();
});

const LIVE: LiveAbout = {
  follows: [{ model: "merchant_activity", layer: "master" }], after_load: true, data_up_to: "2026-12-24T10:42:00+00:00", slow: null,
  sources: [{ ref: "onetimetransaction", loaded: "2026-12-24T10:42:00+00:00" }, { ref: "paninfo", loaded: null }],
};
const at = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

it("says up to when the numbers go, and which model they follow", () => {
  render(<LiveBanner domain="d" live={LIVE} now={new Date("2026-12-24T11:00:00+00:00")} />);
  expect(screen.getByText(`Live. Data up to ${at(LIVE.data_up_to!)}`)).toBeTruthy();
  expect(screen.getByRole("link", { name: "merchant_activity" }).getAttribute("href")).toBe("#/models/d/merchant_activity");
  expect(screen.getByText(/runs after each load/)).toBeTruthy();
  expect(screen.getByText("paninfo").closest("li")!.textContent).toContain("no load yet");
});

it("says that a mart that was never published does not run after a load yet", () => {
  render(<LiveBanner domain="fin" draft live={{ follows: [{ model: "merchant_activity", layer: "master" }], after_load: true, data_up_to: null, sources: [], slow: null }} />);
  expect(screen.getByText(/Once published, it runs after each load/)).toBeTruthy();
});

it("shows the day when the data is not from today", () => {
  render(<LiveBanner domain="d" live={LIVE} now={new Date("2026-12-26T11:00:00+00:00")} />);
  expect(screen.getByText(/^Live\. Data up to/).textContent).toContain(new Date(LIVE.data_up_to!).toLocaleDateString());
});

it("says that it has not run yet, that the last run failed, and that a run is slow", () => {
  const { rerender } = render(<LiveBanner domain="d" live={{ ...LIVE, data_up_to: null, sources: [] }} />);
  expect(screen.getByText("Live. It has not run yet")).toBeTruthy();
  rerender(<LiveBanner domain="d" live={{ ...LIVE, slow: "The last run took 7 minutes." }} failed="It does not build" />);
  expect(screen.getByText(/The last run failed, so these are older numbers\. It does not build/)).toBeTruthy();
  expect(screen.getByText("The last run took 7 minutes.")).toBeTruthy();
});

let spec: ModelSpec;
function Form({ start }: { start: ModelSpec }) {
  const [s, set] = useState(start);
  spec = s;
  return <><ReadChoice spec={s} index={0} setSpec={set} /><LoadForm spec={s} setSpec={set} /></>;
}

it("changes how a mart reads a model, and sets the load that a live mart needs", () => {
  const start: ModelSpec = { ...emptySpec("d"), model: "m", layer: "mart", key: ["id"], inputs: [{ ref: "merchant_activity", alias: "m", kind: "model" }] };
  render(<Form start={start} />);
  expect(screen.queryByText(/Run after each load/)).toBeNull();
  fireEvent.change(screen.getByLabelText("How to read merchant_activity"), { target: { value: "live" } });
  expect(spec.inputs[0].read).toBe("live");
  expect(spec.load).toMatchObject({ pattern: "merge", delete_missing: true, run_after_load: true });
  expect((screen.getByLabelText(/Run after each load/) as HTMLInputElement).checked).toBe(true);
  fireEvent.change(screen.getByLabelText("Only rows of merchant_activity where"), { target: { value: "transactions > 0" } });
  expect(spec.inputs[0].filter).toBe("transactions > 0");
  fireEvent.change(screen.getByLabelText("How to read merchant_activity"), { target: { value: "current" } });
  expect(spec.inputs[0].read).toBe("current");
  expect(spec.load?.run_after_load).toBeFalsy();
});

it("offers no choice in a base or a master, or for an input that reads every version", () => {
  const master: ModelSpec = { ...emptySpec("d"), layer: "master", inputs: [{ ref: "x", alias: "x", kind: "model" }] };
  const { container, rerender } = render(<ReadChoice spec={master} index={0} setSpec={() => {}} />);
  expect(container.textContent).toBe("");
  rerender(<ReadChoice spec={{ ...master, inputs: [{ ref: "paninfo", alias: "p", kind: "object" }] }} index={0} setSpec={() => {}} />);
  expect(container.textContent).toBe("");
  rerender(<ReadChoice spec={{ ...master, layer: "mart", inputs: [{ ref: "paninfo", alias: "p", kind: "object", read: "history" }] }} index={0} setSpec={() => {}} />);
  expect(container.textContent).toBe("");
});

it("lets a mart read an object with the rows that wait in staging", () => {
  render(<Form start={{ ...emptySpec("d"), model: "m", layer: "mart", key: ["id"], inputs: [{ ref: "paninfo", alias: "p", kind: "object" }] }} />);
  fireEvent.change(screen.getByLabelText("How to read paninfo"), { target: { value: "live" } });
  expect(spec.inputs[0].read).toBe("live");
  expect(spec.load).toMatchObject({ delete_missing: true, run_after_load: true });
});

it("names the live marts that ran after a load", () => {
  render(<LiveMartRuns domain="d" runs={[{ model: "a_live", status: "passed", message: "3 updated" }, { model: "b_live", status: "failed", message: "It does not build" }]} />);
  expect(screen.getByRole("link", { name: "a_live" }).getAttribute("href")).toBe("#/models/d/a_live");
  expect(screen.getByText(/It does not build/)).toBeTruthy();
  expect(screen.queryByText(/3 updated/)).toBeNull();
});
