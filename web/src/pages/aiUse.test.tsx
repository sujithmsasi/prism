// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { AiCall, AiTotals, AiUse } from "../api";
import { parseRoute, href } from "../router";
import { crumbsFor } from "../App";
import { AiUsePage, cost, featureLabel, tokens, usageLine } from "./AiUsePage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

const totals = (over: Partial<AiTotals> = {}): AiTotals => ({
  calls: 3, failed: 0, input_tokens: 1200, output_tokens: 800, cache_read_tokens: 6000, cache_write_tokens: 0,
  cache_share: 0.833, cost_usd: 0.0214, cost_complete: true, latency_ms: 5400, used: 2, retried: 1, dropped: 0,
  accepted: 2, sent_back: 0, ...over,
});

const call = (over: Partial<AiCall> = {}): AiCall => ({
  id: "c1", time: "2026-12-12T01:02:03.000+00:00", feature: "examples", request: "finance_accounting/REQ-1",
  stage: "test-record", provider: "anthropic", model: "claude-opus-5-5", status: "ok", error: null, latency_ms: 2100,
  input_tokens: 400, output_tokens: 300, cache_read_tokens: 2000, cache_write_tokens: 0, cost_usd: 0.0082,
  result: "retried", reason: "ex1: row 1 of txn leaves out updated_ts, which the model reads.", outcome: null,
  outcome_by: null, ...over,
});

describe("helpers", () => {
  it("formats tokens, cost and the request line", () => {
    expect(tokens(41200)).toBe("41,200");
    expect(tokens(2_500_000)).toBe("2.5M");
    expect(cost(null)).toBe("no price");
    expect(cost(0.0214)).toBe("$0.02");
    expect(cost(0.0042)).toBe("$0.0042");
    expect(cost(0.5, false)).toBe("$0.50+");
    expect(usageLine(totals())).toBe("3 AI calls, 8,000 tokens, 83% from cache, about $0.02");
    expect(usageLine(totals({ calls: 1, cache_read_tokens: 0, cost_usd: null }))).toBe("1 AI call, 2,000 tokens");
    expect(featureLabel("suggest_check")).toBe("Check help");
    expect(featureLabel(undefined)).toBe("Other");
  });

  it("routes and links to the AI use page", () => {
    expect(parseRoute("#/ai-use?feature=examples&request=finance_accounting%2FREQ-1")).toEqual({
      page: "ai-use", feature: "examples", request: "finance_accounting/REQ-1",
    });
    expect(href.aiUse()).toBe("#/ai-use");
    expect(href.aiUse({ request: "d/REQ-2" })).toBe("#/ai-use?request=d%2FREQ-2");
    expect(crumbsFor({ page: "ai-use", feature: null, request: null }, null)).toEqual([{ label: "AI use" }]);
  });
});

describe("AiUsePage", () => {
  it("shows totals, parts of PRISM and each call with what became of its answer", async () => {
    const urls: string[] = [];
    const body: AiUse = {
      totals: totals(),
      features: [{ feature: "examples", ...totals() }],
      calls: [call(), call({ id: "c2", feature: "model_draft", result: "used", outcome: "accepted", outcome_by: "owner",
                             reason: null }),
              call({ id: "c3", status: "error", error: "The AI service did not accept the key.", result: null, reason: null,
                     cost_usd: null })],
      file: "/x/logs/ai-calls.jsonl",
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      urls.push(String(input));
      return new Response(JSON.stringify(body), { status: 200 });
    });
    wrap(<AiUsePage feature={null} request="finance_accounting/REQ-1" />);
    await waitFor(() => expect(screen.getByText("Latest calls")).toBeTruthy());
    expect(urls[0]).toContain("/api/ai-use?request=finance_accounting%2FREQ-1");
    expect(screen.getAllByText("83%").length).toBeGreaterThan(0);
    expect(screen.getByText("Only request finance_accounting/REQ-1")).toBeTruthy();
    const retried = screen.getByText("Asked again", { selector: "span" });
    expect(retried.getAttribute("title")).toContain("leaves out updated_ts");
    expect(screen.getByText("Accepted", { selector: "span" }).getAttribute("title")).toBe("By owner");
    expect(screen.getByText("Call failed").getAttribute("title")).toContain("did not accept the key");
    expect(screen.getByText("ai-calls.jsonl", { exact: false })).toBeTruthy();
  });

  it("says plainly when there are no calls yet", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ totals: totals({ calls: 0, cost_usd: null, cache_share: 0 }), features: [], calls: [], file: null }), { status: 200 }),
    );
    wrap(<AiUsePage feature="assistant" request={null} />);
    await waitFor(() => expect(screen.getByText("No AI calls yet")).toBeTruthy());
  });
});
