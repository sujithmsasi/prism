// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import type { RestAnswer, RestConnection, RestSource, Run } from "../api";
import { RestSourceFields, linesToValues, pagingPatch, readsPatch, valuesToLines } from "../components/RestSourceFields";
import { queryClient } from "../queries";
import { RunResults } from "./ObjectPage";
import { Checks, RestApiOnboarding } from "./RestApiOnboarding";
import { RestConnectionCard, restDetails, restForm, restKey, restMissing } from "./RestApiSource";

const FLOWS: RestConnection["flows"] = [
  { id: "none", label: "No sign-in", needs: [], optional: [], hint: "" },
  { id: "api_key", label: "API key", needs: ["name", "value"], optional: ["in"], hint: "" },
  { id: "oauth_client_credentials", label: "OAuth client id and secret", needs: ["token_url", "client_id", "client_secret"], optional: ["scope"], hint: "" },
];
const CONN: RestConnection = {
  system: "bookings", connection_ref: "PRISM_BOOKINGS_URL", configured: false, source: null, error: null, is_demo: false, details: null,
  flows: FLOWS, demo_url: "mock://demo-api", demo_curl: "curl 'mock://demo-api/v1/booking-times'", requests_per_minute: 60, key_location: null,
};
const SAVED: RestConnection = {
  ...CONN, configured: true,
  details: { base_url: "https://api.example.com", flow: "api_key", auth: { name: "X-Api-Key", in: "header" }, ca_bundle: "", set: { value: true } },
};
const SOURCE: RestSource = {
  request: { method: "GET", path: "/v1/booking-times", params: {}, headers: {} }, response: { records_path: "$.data" },
  paging: { style: "page_number", param: "page" }, extract: "incremental",
  window: { kind: "changed_since", from_param: "updated_from", format: "iso_utc" }, watermark_column: "updated_at",
};
const ANSWER: RestAnswer = {
  ok: true, message: null, sample_id: "s1", source: SOURCE, columns: { "$.id": "id", "$.updated_at": "updated_at" }, records: 50, calls: 5,
  object: "bookings_booking_times", questions: ["How do deleted records show?"], lists: [], child_tables: [],
  settings: [
    { id: "paging", label: "Paging", status: "checked", note: "The next page has different records.", question: null },
    { id: "deletes", label: "Deleted records", status: "unknown", note: "The sample shows no deleted record.", question: "How do deleted records show?" },
  ],
  profile: {
    sample: { id: "s1", name: "x.csv", size: 1, sha256: "h", uploaded: "" }, rows: 50, candidate_key: ["$.id"],
    columns: ["$.id", "$.updated_at"].map((h) => ({ header: h, name: h.slice(2), type: "string", pattern: null, nulls: 0, null_rate: 0, distinct: 50, examples: ["a"] })),
  } as unknown as RestAnswer["profile"],
};

type Call = { method: string; url: string; body: Record<string, unknown> | null };
function serve(answers: Record<string, unknown>): Call[] {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ method: init?.method ?? "GET", url, body: init?.body ? JSON.parse(String(init.body)) : null });
    const key = Object.keys(answers).find((k) => url.endsWith(k));
    return new Response(JSON.stringify(key ? answers[key] : {}), { status: key ? 200 : 404 });
  });
  return calls;
}
const show = (ui: React.ReactElement) => render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);

beforeEach(() => queryClient.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("REST API settings", () => {
  it("reads and writes parameters as lines", () => {
    const values = linesToValues("status=open\nlimit=50\nall=true\ncode=007\n\n=x\nnote=a=b");
    expect(values).toEqual({ status: "open", limit: 50, all: true, code: "007", note: "a=b" });
    expect(linesToValues(valuesToLines(values))).toEqual(values);
  });

  it("leaves no setting behind when each run reads something else", () => {
    expect(readsPatch(SOURCE, "full")).toEqual({ extract: "full", window: null, recheck: null, initial_from: null });
    expect(readsPatch(SOURCE, "date_range")).toMatchObject({ extract: "incremental", recheck: null, window: { kind: "date_range", days_back: 7, from_param: "updated_from" } });
    expect(readsPatch(SOURCE, "changed_since").recheck).toEqual({ every: "weekly", days: 30 });
  });

  it("reads older days again for page numbers, whichever is picked first", () => {
    const plain: RestSource = { ...SOURCE, paging: { style: "none" } };
    expect(pagingPatch(plain, "offset").recheck).toEqual({ every: "weekly", days: 30 });
    expect(pagingPatch({ ...plain, recheck: { every: "daily", days: 5 } }, "offset")).not.toHaveProperty("recheck");
    expect(pagingPatch({ ...plain, extract: "full", window: null }, "offset")).not.toHaveProperty("recheck");
  });

  it("shows only the paging fields the chosen way needs, and an error under its field", () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <RestSourceFields source={SOURCE} columns={[]} onChange={onChange} errors={[{ loc: ["window", "from_param"], msg: "needed" }]} />,
    );
    expect(screen.getByLabelText("Page parameter")).toBeTruthy();
    expect(screen.queryByLabelText("Where the next link is")).toBeNull();
    expect(within(screen.getByText("From parameter").closest("label")!).getByText("needed")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("How to get the next page"), { target: { value: "next_link" } });
    const patch = onChange.mock.calls[0][0] as RestSource;
    expect(patch.paging).toMatchObject({ style: "next_link", param: null });
    rerender(<RestSourceFields source={{ ...SOURCE, ...patch }} columns={[]} onChange={onChange} />);
    expect(screen.getByLabelText("Where the next link is")).toBeTruthy();
  });
});

describe("REST API connection", () => {
  it("asks again for a secret when the server changes", () => {
    const form = restForm(SAVED);
    expect(restMissing(form, FLOWS, SAVED)).toEqual([]);
    expect(restMissing({ ...form, base_url: "https://other.example.com" }, FLOWS, SAVED)).toEqual(["key"]);
    expect(restDetails({ ...form, auth: { ...form.auth, token_url: "left over", value: " k " } }, FLOWS)).toEqual({
      base_url: "https://api.example.com", auth: { flow: "api_key", name: "X-Api-Key", value: "k", in: "header" },
    });
  });

  it("never shows a saved key, and saves what is typed", async () => {
    const calls = serve({ "/rest/connection": SAVED });
    show(<RestConnectionCard domain="fin" system="bookings" />);
    fireEvent.click(await screen.findByRole("button", { name: /Change/ }));
    const key = screen.getByLabelText("Key") as HTMLInputElement;
    expect([key.type, key.value, key.placeholder]).toEqual(["password", "", "Saved. Leave blank to keep it"]);
    fireEvent.change(screen.getByLabelText("Calls a minute"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
      details: { base_url: "https://api.example.com", auth: { flow: "api_key", name: "X-Api-Key", in: "header" } }, requests_per_minute: 30,
    });
  });
});

describe("New object from a REST API", () => {
  const method = { connector: "rest_api", cdc_tool: null, landing_location: null, connection_ref: "PRISM_BOOKINGS_URL" };
  const DOMAIN = { domain: "fin", owner: "o", objects: [], source_systems: [{ name: "bookings", description: null, methods: [method] }] };

  it("goes from a curl command to a draft, and hides the key", async () => {
    const calls = serve({
      "/api/domains/fin": DOMAIN, "/rest/connection": CONN, "/api/ai/status": { available: true, model: "m" },
      "/rest/curl": { clean: "curl … [secret]", notes: ["This token may end soon."], connection_saved: true, source: SOURCE, connection: SAVED },
      "/rest/try": ANSWER, "/rest/draft": { id: "d1" },
    });
    show(<RestApiOnboarding domain="fin" system="bookings" />);
    const box = (await screen.findByLabelText("curl command")) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "curl https://api.example.com -H 'X-Api-Key: k'" } });
    fireEvent.click(screen.getByRole("button", { name: "Read the command" }));
    await screen.findByText("This token may end soon.");
    expect(box.value).toBe("curl … [secret]");
    fireEvent.click(screen.getByRole("button", { name: "Try it" }));
    await screen.findByText("The next page has different records.");
    expect(screen.queryByText(/changed after this check/)).toBeNull();
    act(() => { queryClient.setQueryData([...restKey("fin", "bookings"), "connection"], { ...SAVED, details: { ...SAVED.details!, base_url: "https://other.example.com" } }); });
    await screen.findByText(/changed after this check/);
    expect((screen.getByLabelText("id is in the key") as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Rule-based draft" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/rest/draft"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/rest/draft"))?.body).toEqual({
      object: "bookings_booking_times", source: SOURCE, sample_id: "s1", key: ["id"], use_ai: false,
    });
    await waitFor(() => expect(window.location.hash).toContain("bookings_booking_times/edit"));
  });

  it("shows the table each list gives, and drafts with the choice made for it (D179)", async () => {
    const column = (h: string) => ({ header: h, name: h.slice(2), type: "string", pattern: null, nulls: 0, null_rate: 0, distinct: 5, max_length: 1, examples: ["a"] });
    const list = { path: "$.slots", choice: "table" as const, suggested: "table" as const, objects: true, items: 80, records: 50, most_items: 2 };
    const answer: RestAnswer = {
      ...ANSWER, columns: { ...ANSWER.columns, "$.slots": "slots" }, lists: [list],
      profile: { ...ANSWER.profile!, columns: [...ANSWER.profile!.columns, column("$.slots")] },
      child_tables: [{ name: "slot", path: "$.slots", key: ["table"], columns: [column("$.table")], items: 80, records: 50, most_items: 2, more_columns: 0 }],
    };
    const calls = serve({
      "/api/domains/fin": DOMAIN, "/rest/connection": SAVED, "/api/ai/status": { available: true, model: "m" }, "/rest/sample": answer,
      "/rest/lists": { lists: [{ ...list, choice: "text" }], child_tables: [] }, "/rest/draft": { id: "d1" },
    });
    show(<RestApiOnboarding domain="fin" system="bookings" />);
    fireEvent.click(await screen.findByRole("button", { name: "Paste a sample answer" }));
    fireEvent.change(screen.getByLabelText("Sample answer"), { target: { value: "{}" } });
    fireEvent.click(screen.getByRole("button", { name: "Read the sample" }));
    await screen.findByText("bookings_booking_times_slot");
    expect(screen.queryByRole("cell", { name: "slots" })).toBeNull(); // its own table, so not a column of the record too
    fireEvent.change(screen.getByLabelText("$.slots becomes"), { target: { value: "text" } });
    await screen.findByRole("cell", { name: "slots" });
    expect(screen.queryByText("bookings_booking_times_slot")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Rule-based draft" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/rest/draft"))?.body).toMatchObject({ lists: { "$.slots": "text" } }));
  });

  it("shows what a run changed in each table", () => {
    const run = { batch_id: "b", file: "/v1/booking-times (REST API)", status: "succeeded", message: "", rows: {},
      rest_api: { window: "everything", pages: 1, records: 2, tables: [{ ref: "times_slot", table: "t", new: 3, changed: 0, unchanged: 1, closed: 2 }] } };
    render(<RunResults results={[run as unknown as Run]} />);
    expect(within(screen.getByLabelText("Changes by table")).getAllByRole("cell").map((c) => c.textContent)).toEqual(["times_slot", "3", "0", "1", "2"]);
  });

  it("says a check is out of date after a change, and lists what to ask", () => {
    render(<Checks answer={ANSWER} changed />);
    expect(screen.getByText(/A setting or the connection changed after this check/)).toBeTruthy();
    expect(screen.getByText("Checked")).toBeTruthy();
    expect(screen.getByText("Not known yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy questions" })).toBeTruthy();
  });
});
