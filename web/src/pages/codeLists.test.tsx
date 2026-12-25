// @vitest-environment jsdom
// Code lists (D218): the page, and the columns of a model that a list fills.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import type { CodeListBrief, CodeListDetail, CodeValue, ModelSpec } from "@/api";
import { CodeColumns } from "@/components/CodeColumns";
import { href, parseRoute } from "@/router";
import { codesOf, codesText, listName, openQuote, rowsOf, valuesOf } from "./codeListEdit";
import { CodeListsPage } from "./CodeListsPage";
import { emptySpec, ownSettings } from "./modelEdit";

const VALUES: CodeValue[] = [
  { value: "refund", meaning: "Money goes back", codes: { aps: ["R", "RF"], fin: ["09"] } },
  { value: "payment", meaning: "The customer pays", codes: { aps: ["P"] } },
];
const BRIEF: CodeListBrief = { list: "transaction_type", description: "Kinds of a payment", status: "published", values: 2, codes: 4, systems: ["aps", "fin"], published: ["aps", "fin"] };
const DETAIL: CodeListDetail = {
  ...BRIEF, spec: { list: "transaction_type", description: "Kinds of a payment", values: VALUES }, versions: [{ version: 1, published_by: "asha", published_at: "2026-12-24T10:00:00+00:00" }],
  used_by: [{ model: "payment_txn", layer: "master", columns: [{ column: "kind", system: "aps" }], checks_changed_rows: true }],
  in_repo: false, has_published: true, difference: null, missing: [],
};
const DRAFT: CodeListDetail = {
  ...DETAIL, status: "draft",
  difference: { new: [{ system: "aps", code: "PY", value: "payment" }], gone: [], changed: [{ system: "aps", code: "R", value: "money_back", before: "refund" }] },
};

let calls: { method: string; url: string; body: unknown }[];
let answers: Record<string, unknown>;

beforeEach(() => {
  calls = [];
  answers = { "/code-lists": [BRIEF], "/sidebar": { domain: "fin", systems: [{ name: "aps" }, { name: "fin" }, { name: "epc" }] }, "/locks/": { enforced: false } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input), method = init?.method ?? "GET";
    if (method !== "GET") calls.push({ method, url, body: typeof init?.body === "string" ? JSON.parse(init.body) : init?.body });
    const key = Object.keys(answers).filter((k) => (k === "/code-lists" ? url.endsWith(k) : `${method} ${url}`.includes(k))).sort((a, b) => b.length - a.length)[0];
    return key && answers[key] ? new Response(JSON.stringify(answers[key]), { status: 200 }) : new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.location.hash = "";
});

let client: QueryClient;
const show = (ui: React.ReactNode) => render(<QueryClientProvider client={(client = new QueryClient())}>{ui}</QueryClientProvider>);
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("the texts of the form", () => {
  it("reads and writes codes with commas between them", () => {
    expect(codesOf("R, RF ,, 09")).toEqual(["R", "RF", "09"]);
    for (const codes of [["A,B", 'say "x"', "R"], ["it's"], [], ['"'], ["A\u3000", "B"]]) expect(codesOf(codesText(codes))).toEqual(codes);
  });
  it("finds a quote that is not closed", () => {
    expect(["R, RF", '"A,B", R', codesText(['5" disc'])].some(openQuote)).toBe(false);
    expect(openQuote('"R, RF')).toBe(true);
  });
  it("sends no blank row and no blank source system", () => {
    expect(valuesOf([...rowsOf(VALUES), { value: " ", meaning: "", codes: { aps: "" } }, { value: "other", meaning: "x", codes: { aps: " , " } }]))
      .toEqual([...VALUES, { value: "other", meaning: "x", codes: {} }]);
  });
  it("makes a name for the list", () => {
    expect(listName(" Transaction type (new) ")).toBe("transaction_type_new");
    expect(listName("2nd ")).toBe("nd");
  });
  it("has an address for each list", () => {
    expect(parseRoute(href.codeLists("fin"))).toEqual({ page: "code-lists", domain: "fin", list: null });
    expect(parseRoute(href.codeLists("fin", "transaction_type"))).toEqual({ page: "code-lists", domain: "fin", list: "transaction_type" });
  });
});

describe("the code lists page", () => {
  it("shows every list, and makes a new one with a free name only", async () => {
    show(<CodeListsPage domain="fin" list={null} />);
    expect(await screen.findByText("Kinds of a payment")).toBeTruthy();
    type("New code list", "Transaction type");
    expect((screen.getByRole("button", { name: "Make the list" }) as HTMLButtonElement).disabled).toBe(true);
    type("New code list", "Card brand");
    fireEvent.click(screen.getByRole("button", { name: "Make the list" }));
    expect(window.location.hash).toBe("#/code-lists/fin/card_brand");
  });

  it("saves a new list as a draft", async () => {
    show(<CodeListsPage domain="fin" list="card_brand" />);
    await screen.findByText("New");
    type("Standard value 1", "visa");
    type("Meaning 1", "A Visa card");
    await screen.findByRole("option", { name: "epc" });
    type("Add a source system", "epc");
    type("Codes of epc 1", "V, 4");
    answers["PUT "] = { ...DRAFT, list: "card_brand", has_published: false, used_by: [], versions: [], spec: { list: "card_brand", values: [{ value: "visa", meaning: "A Visa card", codes: { epc: ["V", "4"] } }] } };
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByText(/This is the first version/)).toBeTruthy();
    expect(calls).toEqual([{ method: "PUT", url: "/api/domains/fin/code-lists/card_brand", body: { description: null, values: [{ value: "visa", meaning: "A Visa card", codes: { epc: ["V", "4"] } }] } }]);
  });

  it("shows the changes and the models before the publish", async () => {
    answers["/code-lists/transaction_type"] = DRAFT;
    answers["POST /api/domains/fin/code-lists/transaction_type/publish"] = DETAIL;
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    const box = within(await screen.findByRole("region", { name: "Before you publish" }));
    expect(box.getByText("New codes (1)")).toBeTruthy();
    expect(box.getByText(/refund is now money_back/)).toBeTruthy();
    expect(box.getByText("1 model uses this list: payment_txn")).toBeTruthy();
    expect(box.getByText(/run Check changed rows there again first/)).toBeTruthy();
    fireEvent.click(box.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Before you publish" })).toBeNull());
    expect(screen.getByText(/Version 1, published/)).toBeTruthy();
  });

  it("does not publish while a change is not saved, or when a model needs the codes", async () => {
    answers["/code-lists/transaction_type"] = { ...DRAFT, missing: ["payment_txn uses the codes of aps"] };
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    const publish = await screen.findByRole("button", { name: "Publish" });
    expect((publish as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/payment_txn uses the codes of aps/)).toBeTruthy();
    type("Meaning 1", "Another text");
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
    type("Meaning 1", "Money goes back");
    expect(screen.getByRole("button", { name: "Publish" })).toBeTruthy();
  });

  it("puts the rows of an Excel file in the form, and saves nothing", async () => {
    answers["/code-lists/transaction_type"] = DETAIL;
    answers["POST /api/domains/fin/code-lists/read-excel"] = { values: [{ value: "fee", meaning: "A cost", codes: { epc: ["F"] } }] };
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    await screen.findByText(/Models that use this list \(1\)/);
    fireEvent.change(screen.getByLabelText("Read the rows from an Excel file"), { target: { files: [new File(["x"], "codes.xlsx")] } });
    expect(await screen.findByDisplayValue("fee")).toBeTruthy();
    expect(screen.queryByDisplayValue("refund")).toBeNull();
    expect((screen.getByLabelText("Codes of epc 1") as HTMLInputElement).value).toBe("F");
    expect(calls.map((c) => c.method)).toEqual(["POST"]);
  });

  it("finds a row in a long list, and changes the right one", async () => {
    const values = Array.from({ length: 150 }, (_, n) => ({ value: `v${n}`, meaning: `Meaning ${n}`, codes: { aps: [`C${n}`] } }));
    answers["/code-lists/transaction_type"] = { ...DETAIL, spec: { list: "transaction_type", values } };
    answers["PUT "] = DRAFT;
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    expect(await screen.findByText("Show 50 more of 50")).toBeTruthy();
    type("Find a value, a meaning or a code", "c149");
    type("Standard value 150", "last");
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    const sent = (calls[0]!.body as { values: { value: string }[] }).values;
    expect(sent).toHaveLength(150);
    expect(sent[149]!.value).toBe("last");
  });
});

describe("what a person types", () => {
  it("stays when another task reads everything again", async () => {
    answers["/code-lists/transaction_type"] = DETAIL;
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    fireEvent.change(await screen.findByLabelText("Meaning 1"), { target: { value: "My text" } });
    answers["/code-lists/transaction_type"] = DRAFT;
    await act(() => client.invalidateQueries());
    expect(screen.getByDisplayValue("My text")).toBeTruthy();
  });

  it("also stays in a list that is not saved yet", async () => {
    show(<CodeListsPage domain="fin" list="card_brand" />);
    fireEvent.change(await screen.findByLabelText("Meaning 1"), { target: { value: "My text" } });
    await act(() => client.invalidateQueries());
    expect(screen.getByDisplayValue("My text")).toBeTruthy();
  });

  it("keeps the row of a search in sight, and puts a new row of a long list at the top", async () => {
    const values = Array.from({ length: 150 }, (_, n) => ({ value: `v${n}`, meaning: "x", codes: { aps: [`C${n}`] } }));
    answers["/code-lists/transaction_type"] = { ...DETAIL, spec: { list: "transaction_type", values } };
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    fireEvent.change(await screen.findByLabelText("Find a value, a meaning or a code"), { target: { value: "c149" } });
    type("Codes of aps 150", "Z");
    expect(screen.getByDisplayValue("v149")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add a standard value" }));
    expect((screen.getByLabelText("Standard value 1") as HTMLInputElement).value).toBe("");
  });

  it("is not saved with an open quote, and an old error goes away", async () => {
    answers["/code-lists/transaction_type"] = DETAIL;
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    fireEvent.change(await screen.findByLabelText("Codes of aps 1"), { target: { value: '"R, RF' } });
    expect(screen.getByText("A quote is not closed in the codes of refund")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save draft" }) as HTMLButtonElement).disabled).toBe(true);
    type("Codes of aps 1", "R, nosuch");
    answers["PUT /api/domains/fin/code-lists/transaction_type"] = null; // the server refuses it
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    type("Codes of aps 1", "R, X");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("asks before a list or a draft goes away", async () => {
    answers["/code-lists/transaction_type"] = { ...DETAIL, used_by: [] };
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete the list" }));
    expect(calls).toEqual([]);
    answers["DELETE "] = { deleted: true };
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete it" }));
    await waitFor(() => expect(window.location.hash).toBe("#/code-lists/fin"));
    expect(calls.map((c) => c.method)).toEqual(["DELETE"]);
  });

  it("says when a source system is not in the domain", async () => {
    answers["/code-lists/transaction_type"] = { ...DETAIL, spec: { list: "transaction_type", values: [{ value: "a", meaning: "x", codes: { nosuch: ["R"] } }] } };
    show(<CodeListsPage domain="fin" list="transaction_type" />);
    expect(await screen.findByText("This domain has no source system nosuch")).toBeTruthy();
  });
});

describe("a column from a code list", () => {
  let now: ModelSpec;
  function page(over: Partial<ModelSpec> = {}) {
    function Page() {
      const [spec, setSpec] = useState<ModelSpec>({ ...emptySpec("fin"), model: "payment_txn", key: ["payment_id"], ...over });
      now = spec;
      return <CodeColumns domain="fin" spec={spec} setSpec={setSpec} columns={[["payment_id", "bigint"], ["txn_code", "string"], ["paid_at", "timestamp"], ["transaction_type", "string"]].map(([name, t]) => ({ name: name!, type: t!, description: null }))} />;
    }
    show(<Page />);
  }

  it("is chosen, not typed", async () => {
    page();
    fireEvent.change(await screen.findByLabelText("Add a column from a code list"), { target: { value: "transaction_type" } });
    expect(now.codes).toEqual([{ column: "transaction_type_2", list: "transaction_type", system: "", from_column: "" }]);
    expect(within(screen.getByLabelText("Column with the source code")).queryByRole("option", { name: "paid_at" })).toBeNull(); // a time is no code
    type("Column with the source code", "txn_code");
    type("Codes of which source system", "aps");
    type("What the new column gets", "meaning");
    type("Name of the new column from the list", "kind");
    expect(now.codes).toEqual([{ column: "kind", list: "transaction_type", system: "aps", from_column: "txn_code", gives: "meaning" }]);
    expect(ownSettings(now).codes).toEqual(now.codes); // a new draft of the agent keeps it
    fireEvent.click(screen.getByLabelText("Remove the column from transaction_type"));
    expect(now.codes).toEqual([]);
  });

  it("cannot use a list that is not published", async () => {
    answers["/code-lists"] = [{ ...BRIEF, status: "draft", published: null }];
    page({ codes: [{ column: "kind", list: "transaction_type", system: "aps", from_column: "txn_code" }] });
    expect(await screen.findByText("transaction_type is not published yet")).toBeTruthy();
    expect((screen.getByRole("option", { name: "transaction_type: not published yet" }) as HTMLOptionElement).disabled).toBe(true);
  });
});
