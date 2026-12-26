// @vitest-environment jsdom
// Surrogate keys, and links to the row or the version in another model (D216).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import type { LinkOptions, ModelSpec } from "@/api";
import { KeysAndLinks } from "@/components/KeysAndLinks";
import { emptySpec, ownSettings, withoutLinkInputs, withoutOpenLinks } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const COLUMNS = [["payment_id", "bigint"], ["card", "bigint"], ["paid_at", "timestamp"], ["amount", "decimal(18,2)"]]
  .map(([name, type]) => ({ name, type, description: null }));
const CARD: LinkOptions["models"][number] =
  { model: "payment_card", layer: "master", surrogate_key: "payment_card_sk", keeps_history: true, on: { card_id: "card" }, fits: { card_id: ["payment_id", "card", "amount"] } };
const OPTIONS: LinkOptions = {
  surrogate_key: "card_payment_sk",
  models: [CARD, { model: "merchant", layer: "master", surrogate_key: null, keeps_history: false, on: { merchant_id: "" }, fits: { merchant_id: [] } }],
};
const base = (over: Partial<ModelSpec> = {}): ModelSpec => ({
  ...emptySpec("fin"), model: "card_payment", key: ["payment_id"], inputs: [{ ref: "payment", alias: "p", kind: "object" }],
  build: { mode: "sql", sql: "SELECT p.payment_id, p.card, p.paid_at, p.amount FROM p" }, ...over,
});

let now: ModelSpec;
let sent: Record<string, unknown>[];
function page(start: ModelSpec, options = OPTIONS) {
  sent = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_, init) => {
    sent.push(JSON.parse(String(init?.body)).spec);
    return new Response(JSON.stringify(options), { status: 200 });
  });
  function Page() {
    const [spec, setSpec] = useState(start);
    now = spec;
    return <KeysAndLinks domain="fin" spec={spec} setSpec={setSpec} columns={COLUMNS} />;
  }
  render(<QueryClientProvider client={new QueryClient()}><Page /></QueryClientProvider>);
}
const choose = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("the surrogate key", () => {
  it("gets a proposed name, and is a number unless a person says text", async () => {
    page(base({ history: "scd2" }));
    await screen.findByLabelText("Add a link");
    fireEvent.click(screen.getByRole("checkbox", { name: "Surrogate key" }));
    expect(now.surrogate_key).toBe("card_payment_sk");
    expect(screen.getByText("card_payment_sk_version")).toBeTruthy(); // the table keeps history
    choose("Type of the surrogate key", "text");
    choose("Name of the surrogate key", "payment_sk");
    expect(now).toMatchObject({ surrogate_key: "payment_sk", surrogate_key_type: "text" });
    fireEvent.click(screen.getByRole("checkbox", { name: "Surrogate key" }));
    expect(now).toMatchObject({ surrogate_key: null, surrogate_key_type: "number" });
  });
});

describe("a link", () => {
  it("is added with the columns that PRISM proposes, and can look for the version of a time", async () => {
    page(base());
    const add = await screen.findByLabelText("Add a link");
    expect((within(add).getByText(/merchant/) as HTMLOptionElement).disabled).toBe(true); // it has no surrogate key yet
    choose("Add a link", "payment_card");
    expect(now.links).toEqual([{ model: "payment_card", column: "payment_card_sk", on: { card_id: "card" } }]);
    choose("Which version", "paid_at");
    choose("Column for card_id", "amount");
    choose("When a row has no match", "fail");
    expect(now.links![0]).toMatchObject({ on: { card_id: "amount" }, as_of: "paid_at", no_match: "fail" });
    expect(screen.getByText("payment_card_sk_version")).toBeTruthy();
    choose("Which version", "");
    expect(now.links![0].as_of).toBeNull();
    choose("Add a link", "payment_card");
    expect(now.links!.map((k) => k.column)).toEqual(["payment_card_sk", "payment_card_sk_2"]);
    fireEvent.click(screen.getAllByRole("button", { name: "Remove the link to payment_card" })[0]);
    expect(now.links!.map((k) => k.column)).toEqual(["payment_card_sk_2"]);
  });

  it("asks with the columns of the SQL only, not with the ones that PRISM adds", async () => {
    page(base({ surrogate_key: "amount" }));
    await screen.findByLabelText("Add a link");
    expect((sent[0].columns as { name: string }[]).map((c) => c.name)).toEqual(["payment_id", "card", "paid_at"]);
  });

  it("says when the other model has no surrogate key any more", async () => {
    page(base({ links: [{ model: "merchant", column: "merchant_sk", on: { merchant_id: "card" } }] }));
    expect(await screen.findByText("merchant has no surrogate key")).toBeTruthy();
    expect(screen.queryByLabelText("Which version")).toBeNull(); // it keeps no history
  });
});

describe("a link without a column", () => {
  it("is not in the preview, which gives the columns to choose from", () => {
    const [done, open] = ["card", ""].map((c) => ({ model: "payment_card", column: `${c}_sk`, on: { card_id: c } }));
    expect(withoutOpenLinks(base({ links: [done, open] })).links).toEqual([done]);
    const spec = base({ links: [done] });
    expect(withoutOpenLinks(spec)).toBe(spec);
  });
});

describe("the input that PRISM adds for a version", () => {
  const history = { ref: "payment_card", alias: "payment_card_history", kind: "model" as const, read: "history" as const, on_change: "ignore" as const };
  const links = [{ model: "payment_card", column: "payment_card_sk", on: { card_id: "card" }, as_of: "paid_at" }];

  it("is not shown, unless the SQL reads it", () => {
    const spec = base({ links });
    expect(withoutLinkInputs({ ...spec, inputs: [...spec.inputs, history] })).toEqual(spec);
    const read = { ...spec, inputs: [...spec.inputs, history], build: { mode: "sql" as const, sql: "SELECT * FROM payment_card_history" } };
    expect(withoutLinkInputs(read)).toBe(read);
    const own = { ...base(), inputs: [...spec.inputs, history] }; // no link asks for it
    expect(withoutLinkInputs(own)).toBe(own);
    const second = { ...history, alias: "payment_card_history_2" }; // the name was taken
    expect(withoutLinkInputs({ ...spec, inputs: [...spec.inputs, second] })).toEqual(spec);
    const some = { ...spec, inputs: [...spec.inputs, { ...history, filter: "country = 'IN'" }] }; // PRISM adds none with a filter
    expect(withoutLinkInputs(some)).toBe(some);
  });

  it("keeps the key and the links when the agent builds the SQL again", () => {
    expect(ownSettings(base({ surrogate_key: "payment_sk", links }))).toMatchObject({ surrogate_key: "payment_sk", links });
  });
});
