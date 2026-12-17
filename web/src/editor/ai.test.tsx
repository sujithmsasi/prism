// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AiDraftPanel, SpecEditor } from "./SpecEditor";
import { useTicks } from "../components/AiReview";
import { AiDraftChoice } from "../pages/OnboardWizard";
import type { AiDraftInfo, ReviewItem } from "../api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const base: AiDraftInfo = { drafter: "ai", provider: "anthropic", model: "claude-opus-5-5", rationale: [], notice: null, tries: 1 };

describe("AiDraftPanel", () => {
  it("shows the model and the rationale for an AI draft", () => {
    render(<AiDraftPanel info={{ ...base, rationale: ["Payout Reference is unique.", "Amounts are decimals."] }} />);
    expect(screen.getByText(/Drafted with AI/)).toBeTruthy();
    expect(screen.getByText("anthropic · claude-opus-5-5")).toBeTruthy();
    expect(screen.getByText("Payout Reference is unique.")).toBeTruthy();
  });

  it("shows how sure the draft is and why, and asks for a close look when low", () => {
    const confidence = { level: "low" as const, reasons: ["The key (payout_reference) was picked from column names."], needs_review: true };
    render(<AiDraftPanel info={{ ...base, confidence }} />);
    expect(screen.getByTestId("ai-confidence").textContent).toBe("Low confidence: check closely");
    expect(screen.getByRole("list", { name: "Why this confidence level" }).textContent).toContain("picked from column names");
    expect(screen.getByText(/must look at this draft closely/)).toBeTruthy();
  });

  it("lists what to check, with a tick box per item, and counts what is left", () => {
    const items: ReviewItem[] = [
      { id: "key", label: "Key columns", text: "payout_reference. Check that these pick out exactly one row." },
      { id: "load", label: "Load pattern", text: "Each file has only new or changed rows.", changed: true },
    ];
    const { result, rerender } = renderHook(({ list }) => useTicks(list), { initialProps: { list: items } });
    const view = () => render(<AiDraftPanel info={{ ...base, confidence: { level: "high", reasons: ["ok"], needs_review: false } }} ticks={result.current} />);
    view();
    expect(screen.getByRole("group", { name: "Check these things" }).textContent).toContain("2 of 2 still to tick");
    expect(screen.getByText("Changed")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Key columns" }));
    rerender({ list: items });
    expect(result.current.checkedIds).toEqual(["key"]);
    expect(result.current.allTicked).toBe(false);
    // an item whose text changes (the key was edited) must be ticked again
    rerender({ list: [{ ...items[0], text: "batch_number. Check that these pick out exactly one row." }, items[1]] });
    expect(result.current.checkedIds).toEqual([]);
  });

  it("shows the fallback notice when the rule-based draft was used", () => {
    render(<AiDraftPanel info={{ ...base, drafter: "rules", notice: "AI draft unavailable: No API key." }} />);
    expect(screen.getByText(/AI draft not used/)).toBeTruthy();
    expect(screen.getByText("AI draft unavailable: No API key.")).toBeTruthy();
  });
});

describe("AiDraftChoice", () => {
  it("says why AI is not set up and that it falls back", () => {
    render(<AiDraftChoice status={{ provider: "anthropic", model: "claude-opus-5-5", available: false, reason: "No API key: set ANTHROPIC_API_KEY in .env and restart PRISM." }} />);
    expect(screen.getByText("AI drafting is not set up")).toBeTruthy();
    expect(screen.getByText(/set ANTHROPIC_API_KEY/)).toBeTruthy();
  });

  it("names the model when available", () => {
    render(<AiDraftChoice status={{ provider: "anthropic", model: "claude-opus-5-5", available: true, reason: null }} />);
    expect(screen.getByText("claude-opus-5-5")).toBeTruthy();
  });
});

describe("Approve on an AI draft (D153)", () => {
  const spec = {
    spec_version: 1, domain: "fin", object: "payouts", description: null, owner: "o",
    source: { system: "adyen", connector: "file_csv", location: "l", file_pattern: "*.csv" },
    columns: [{ name: "payout_reference", source: "Payout Reference", type: "string", required: true }],
    key: ["payout_reference"], key_description: null, tests: { generated: [], business: [] }, tags: [], group: null,
    freshness_tier: "end_of_day", load_mode: "incremental_file", schema_change: "stop_and_flag",
    datalake: { history: "scd2" }, base: { enabled: false, history: "scd1", dedupe: "exact_duplicates" },
  };
  const review: ReviewItem[] = [
    { id: "key", label: "Key columns", text: "payout_reference. Check that these pick out exactly one row." },
    { id: "load", label: "Load pattern", text: "Each file has only new or changed rows." },
    { id: "sensitive", label: "Personal or card columns", text: "No column name looks personal." },
  ];
  const draft = {
    id: "d1", kind: "object", domain: "fin", object: "payouts", base_version: null, spec, status: "draft", source: "onboard",
    source_event: null, valid: true, errors: [], change: { kind: "new" }, author: "a", created: "t", updated: "t",
    approved_by: null, approved_at: null, published_version: null, published_at: null, yaml: "x", live_yaml: "",
    drafter: "ai", review,
    ai: { ...base, confidence: { level: "medium", reasons: ["Only 15 sample rows were checked."], needs_review: false } },
  };

  it("stays off until every item is ticked, and sends the ticks", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
      if (method === "GET" && url.endsWith("/api/objects/fin/payouts")) return new Response('"not found"', { status: 404 });
      if (url.endsWith("/drafts")) return ok(draft);
      if (url.endsWith("/api/spec/preview")) return ok({ valid: true, errors: [], yaml: "x", change: { kind: "new" } });
      if (url.endsWith("/approve")) return ok({ ...draft, status: "approved" });
      return ok({});
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <SpecEditor domain="fin" object="payouts" event={null} />
      </QueryClientProvider>,
    );
    await screen.findByRole("group", { name: "Check these things" });
    const approve = (await screen.findByRole("button", { name: /Approve/ })) as HTMLButtonElement;
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/spec/preview"))).toBe(true));
    expect(approve.disabled).toBe(true);
    for (const item of review) fireEvent.click(screen.getByRole("checkbox", { name: item.label }));
    await waitFor(() => expect(approve.disabled).toBe(false));
    fireEvent.click(approve);
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/approve"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/approve"))?.body).toEqual({ confirm_breaking: false, checked: ["key", "load", "sensitive"] });
  });
});
