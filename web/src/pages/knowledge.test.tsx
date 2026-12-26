// @vitest-environment jsdom
// The Knowledge page (D221): starter notes come in as drafts, a person approves a note, and the search finds it.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { KnowledgeOverview, Note, NoteRow, NoteView } from "@/api";
import { href, parseRoute } from "@/router";
import { KnowledgePage, namesOf } from "./KnowledgePage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.location.hash = "";
});

const ENTRY = "payments/one_row_is_one_entry_not_one_payment";

function row(id: string, title: string, over: Partial<NoteRow> = {}): NoteRow {
  return {
    id, area: "payments", title, kind: "industry", applies_to: { systems: ["adyen"], objects: [], columns: ["journal_type"] }, terms: [],
    source: { title: "Adyen documentation: Settlement details report", link: "https://docs.adyen.com/reporting", read_on: "2026-12-26" },
    status: "draft", written_by: "PRISM starter notes", written_at: "2026-12-26T06:00:00+00:00", approved_by: null, approved_at: null,
    check_again_after: null, retired_by: null, retired_at: null, retire_reason: null, hash: "abc123abc123", check_again: false, change_waiting: false, ...over,
  };
}
const note = (r: NoteRow, text: string): Note => ({ ...r, text });

const TEN = Array.from({ length: 10 }, (_, n) => (n === 0 ? row(ENTRY, "One row is one entry, not one payment") : row(`payments/note_${n}`, `Fee rule ${n}`)));
const overview = (notes: NoteRow[], added = notes.length): KnowledgeOverview => ({
  notes, kinds: ["industry", "company", "learned", "technology"], areas: notes.length ? ["payments"] : [], unreadable: [], limits: { title: 120, text: 4000 },
  counts: { approved: notes.filter((n) => n.status === "approved").length, draft: notes.filter((n) => n.status === "draft").length, retired: 0 },
  folder: { path: "/work/warehouse/_prism/knowledge/notes", kept: false }, starter: [{ area: "payments", title: "Payments", notes: 10, added }],
});

function show(props: Parameters<typeof KnowledgePage>[0], answers: Record<string, unknown>) {
  const calls: { path: string; method: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://prism");
    const key = `${init?.method ?? "GET"} ${url.pathname.replace("/api/knowledge", "") || "/"}`;
    calls.push({ path: key, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : Object.fromEntries(url.searchParams) });
    const answer = answers[key];
    if (answer instanceof Response) return answer.clone();
    if (typeof answer === "function") return new Response(JSON.stringify(answer(url.searchParams)));
    return new Response(JSON.stringify(answer ?? { detail: "Not found" }), { status: key in answers ? 200 : 404 });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><KnowledgePage {...props} /></QueryClientProvider>);
  return calls;
}

describe("knowledge page", () => {
  it("adds the starter notes as drafts (A1)", async () => {
    const calls = show({ note: null, fresh: false }, { "GET /": overview([], 0), "POST /starter": overview(TEN) });
    expect(await screen.findByText("No note yet")).toBeTruthy();
    expect(screen.getByText(/Reset local data removes them/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add the starter notes for payments" }));
    await screen.findByRole("link", { name: "One row is one entry, not one payment" });
    expect(calls.at(-1)).toMatchObject({ path: "POST /starter", body: { area: "payments" } });
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(10);
    for (const r of rows) expect(within(r).getByText("Draft")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /starter notes/ })).toBeNull();
    expect(screen.getByRole("link", { name: "One row is one entry, not one payment" })).toHaveProperty("hash", href.knowledge(ENTRY));
  });

  it("approves a draft and shows who did it (A3)", async () => {
    const draft = note(TEN[0]!, "Each line of the report is one journal entry.");
    const approved = note({ ...TEN[0]!, status: "approved", approved_by: "Asha", approved_at: "2026-12-26T06:10:00+00:00", check_again_after: "2027-06-26" }, draft.text);
    const calls = show({ note: ENTRY, fresh: false }, {
      "GET /note": { id: ENTRY, note: null, draft } satisfies NoteView, "POST /approve": { id: ENTRY, note: approved, draft: null } satisfies NoteView,
    });
    expect(await screen.findByText("This note is a draft")).toBeTruthy();
    expect(screen.getByText(/Ask PRISM does not use a draft/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Retire/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    const card = await screen.findByLabelText("Approved note");
    expect(calls.at(-1)).toMatchObject({ path: "POST /approve", body: { id: ENTRY } });
    expect(within(card).getByText("Approved")).toBeTruthy();
    expect(within(card).getByText("Asha").textContent).toContain("2026-12-26");
    expect(within(card).getByText("2027-06-26")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.getByRole("button", { name: /Retire/ })).toBeTruthy();
  });

  it("says why a note cannot be approved", async () => {
    show({ note: ENTRY, fresh: false }, {
      "GET /note": { id: ENTRY, note: null, draft: note(TEN[0]!, "Text.") },
      "POST /approve": new Response(JSON.stringify({ detail: "Sign in before you approve a note" }), { status: 422 }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    expect(await screen.findByText(/Sign in before you approve a note/)).toBeTruthy();
    // The page says which draft the person read, so a draft that changed after that is not approved
    expect(vi.mocked(globalThis.fetch).mock.calls.map(([, init]) => init?.body).filter(Boolean).at(-1)).toBe(JSON.stringify({ id: ENTRY, seen: "abc123abc123" }));
    expect(screen.getByText("This note is a draft")).toBeTruthy();
  });

  it("shows the notes that PRISM found for the words, best first (A4)", async () => {
    const notes = [{ ...TEN[0]!, status: "approved" as const, approved_by: "Asha" }, ...TEN.slice(1)];
    // PRISM does the search: the page has no rule of its own, and keeps the order it gets
    const found = (q: URLSearchParams) => (q.get("q") === "entry" ? [{ id: "payments/note_4" }, { id: ENTRY }] : []);
    const calls = show({ note: null, fresh: false }, { "GET /": overview(notes), "GET /search": found });
    await screen.findByRole("link", { name: "Fee rule 1" });
    fireEvent.change(screen.getByLabelText("Search the notes"), { target: { value: "entry" } });
    await waitFor(() => expect(screen.getAllByRole("row").slice(1)).toHaveLength(2));
    expect(within(screen.getAllByRole("row")[1]!).getByRole("link").textContent).toBe("Fee rule 4");
    expect(within(screen.getAllByRole("row")[2]!).getByRole("link").textContent).toBe("One row is one entry, not one payment");
    expect(calls.at(-1)).toMatchObject({ path: "GET /search", body: { q: "entry", every_state: "true", limit: "50" } });
    fireEvent.change(screen.getByLabelText("State"), { target: { value: "approved" } });
    expect(screen.getAllByRole("row").slice(1)).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Search the notes"), { target: { value: "adyen" } }); // a name the page has, but PRISM found nothing
    expect(await screen.findByText("No note fits")).toBeTruthy();
  });

  it("shows the approved text while a change waits, and retires a note with a reason", async () => {
    const approved = note({ ...TEN[0]!, status: "approved", approved_by: "Asha", approved_at: "2026-12-26T06:10:00+00:00" }, "The approved text.");
    const change = note(TEN[0]!, "The new text.");
    const view = show({ note: ENTRY, fresh: false }, { "GET /note": { id: ENTRY, note: approved, draft: change }, "DELETE /draft": { id: ENTRY, note: approved, draft: null },
      "POST /retire": { id: ENTRY, note: { ...approved, status: "retired", retired_by: "Asha", retire_reason: "The report changed." }, draft: null } });
    expect(await screen.findByText("A change to this note waits for approval")).toBeTruthy();
    expect(within(screen.getByLabelText("The change that waits")).getByText("The new text.")).toBeTruthy();
    expect(within(screen.getByLabelText("Approved note")).getByText("The approved text.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Discard the draft" }));
    await waitFor(() => expect(screen.queryByLabelText("The change that waits")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Retire" }));
    expect(screen.getByRole("button", { name: "Retire the note" })).toHaveProperty("disabled", true);
    fireEvent.change(screen.getByLabelText("Why is this note retired?"), { target: { value: "The report changed." } });
    fireEvent.click(screen.getByRole("button", { name: "Retire the note" }));
    expect(await screen.findByLabelText("Retired note")).toBeTruthy();
    expect(view.at(-1)).toMatchObject({ path: "POST /retire", body: { id: ENTRY, reason: "The report changed." } });
    expect(screen.getByText(/The report changed\./)).toBeTruthy();
  });

  it("saves a new note as a draft and opens it", async () => {
    const calls = show({ note: null, fresh: true }, { "GET /": overview(TEN), "PUT /note": { id: "payments/fee_rows", note: null, draft: note(row("payments/fee_rows", "Fee rows"), "A fee row is a debit.") } });
    const save = screen.getByRole("button", { name: "Save as a draft" });
    expect(save).toHaveProperty("disabled", true);
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Fee rows" } });
    fireEvent.change(screen.getByLabelText("Area"), { target: { value: "payments" } });
    fireEvent.change(screen.getByLabelText("The note"), { target: { value: "x".repeat(4001) } });
    expect(await screen.findByText(/4,001 of 4,000 letters/)).toBeTruthy(); // the limit comes from PRISM
    expect(save).toHaveProperty("disabled", true);
    fireEvent.change(screen.getByLabelText("The note"), { target: { value: "A fee row is a debit." } });
    fireEvent.change(screen.getByLabelText("Columns"), { target: { value: "journal_type, net_debit" } });
    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "Adyen documentation" } });
    fireEvent.click(save);
    await waitFor(() => expect(window.location.hash).toBe(href.knowledge("payments/fee_rows")));
    expect(calls.find((c) => c.path === "PUT /note")).toMatchObject({ body: { id: null, values: {
      title: "Fee rows", area: "payments", kind: "industry", text: "A fee row is a debit.",
      applies_to: { systems: [], objects: [], columns: ["journal_type", "net_debit"] }, terms: [], source: { title: "Adyen documentation", link: null, read_on: null } } } });
  });

  it("has its own address for the list, one note and a new note", () => {
    expect(parseRoute(href.knowledge())).toEqual({ page: "knowledge", note: null, fresh: false });
    expect(parseRoute(href.knowledge(ENTRY))).toEqual({ page: "knowledge", note: ENTRY, fresh: false });
    expect(parseRoute(href.newNote())).toEqual({ page: "knowledge", note: null, fresh: true });
    expect(namesOf(" adyen, , aps ")).toEqual(["adyen", "aps"]);
  });
});
