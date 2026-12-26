// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { crumbsFor } from "./App";
import type { ObjectSummary, SearchHit } from "./api";
import { CommandPalette, hitToItem } from "./components/CommandPalette";
import { aiPill } from "./components/layout/AppShell";
import { pushRecent, readRecent } from "./lib/recent";
import { filterObjects, filtersFrom } from "./pages/SourceSystemPage";
import { attentionLink } from "./pages/DomainHome";
import { href, parseRoute } from "./router";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("attention links", () => {
  it("opens a draft of a new object (an imported table) in the spec editor, not onboarding", () => {
    const item = { object: "aps_chargeback", system: "aps", kind: "draft", severity: "warn", message: "New object waiting for review",
      time: null, draft_id: "d1", new_object: true } as const;
    expect(attentionLink("fin", item as never)).toBe("#/objects/fin/aps_chargeback/edit");
    expect(attentionLink("fin", { ...item, new_object: false } as never)).toBe("#/objects/fin/aps_chargeback/edit");
  });
});

describe("routes", () => {
  it("parses source system routes with filters in the query string", () => {
    const r = parseRoute("#/domains/fin/sources/erp_core?status=failed&group=gl");
    expect(r.page).toBe("system");
    if (r.page !== "system") return;
    expect([r.domain, r.system, r.tab]).toEqual(["fin", "erp_core", "objects"]);
    expect(filtersFrom(r.query)).toEqual({ q: "", status: "failed", mode: "", group: "gl", method: "" });
    expect(parseRoute("#/domains/fin/sources/x/runs")).toMatchObject({ page: "system", tab: "runs" });
    expect(parseRoute("#/settings/llm")).toEqual({ page: "settings", section: "llm" });
    expect(parseRoute("#/objects/fin/o/tests")).toEqual({ page: "object", domain: "fin", object: "o", tab: "tests" });
  });

  it("builds system links and drops empty filters", () => {
    expect(href.system("fin", "bank_gateway")).toBe("#/domains/fin/sources/bank_gateway");
    expect(href.system("fin", "bank_gateway", "objects", { q: "", status: "failed" })).toBe("#/domains/fin/sources/bank_gateway?status=failed");
    expect(href.system("fin", "bank_gateway", "drafts")).toBe("#/domains/fin/sources/bank_gateway/drafts");
  });
});

describe("breadcrumbs", () => {
  it("follow domain > source system > object > tab", () => {
    const crumbs = crumbsFor(parseRoute("#/objects/fin/gl_account/runs"), "erp_core");
    expect(crumbs.map((c) => c.label)).toEqual(["fin", "erp_core", "gl_account", "Runs"]);
    expect(crumbs[1].href).toBe("#/domains/fin/sources/erp_core");
    expect(crumbs[3].href).toBeUndefined();
    expect(crumbsFor(parseRoute("#/domains/fin/sources/finance_ledger"), null).map((c) => c.label)).toEqual(["fin", "finance_ledger"]);
    expect(crumbsFor(parseRoute("#/objects/fin/x/edit"), null).map((c) => c.label)).toEqual(["fin", "x", "Edit spec"]);
  });
});

const obj = (o: Partial<ObjectSummary>): ObjectSummary => ({
  domain: "fin", object: "x", description: null, owner: "o", system: "s", connector: "jdbc", freshness_tier: "end_of_day",
  load_mode: "incremental_file", history: "scd1", table_name: "t", column_count: 1, key: ["a"], spec_version: 1, last_run: null,
  tests: { total: 0, passed: 0, failed: 0, warned: 0 }, open_alerts: 0, base_rows: 0, health: "never_run", group: null, tags: [],
  ...o,
});

describe("objects table filters", () => {
  it("filter by text, status, load mode and group", () => {
    const rows = [
      obj({ object: "gl_account", group: "gl", health: "healthy" }),
      obj({ object: "vendor", group: "ap", load_mode: "full_file", tags: ["reference"] }),
      obj({ object: "fx_rate", group: "ref", health: "failed", source: { source_table: "fx_rate_daily" } }),
    ];
    const none = { q: "", status: "" as const, mode: "", group: "" };
    expect(filterObjects(rows, { ...none, q: "GL_" }).map((o) => o.object)).toEqual(["gl_account"]);
    expect(filterObjects(rows, { ...none, q: "reference" }).map((o) => o.object)).toEqual(["vendor"]);
    expect(filterObjects(rows, { ...none, q: "daily" }).map((o) => o.object)).toEqual(["fx_rate"]);
    expect(filterObjects(rows, { ...none, status: "failed" }).map((o) => o.object)).toEqual(["fx_rate"]);
    expect(filterObjects(rows, { ...none, mode: "full_file" }).map((o) => o.object)).toEqual(["vendor"]);
    expect(filterObjects(rows, { ...none, group: "gl" }).map((o) => o.object)).toEqual(["gl_account"]);
  });
});

describe("recent objects", () => {
  it("keeps the five most recent, newest first, without duplicates", () => {
    window.localStorage.clear();
    for (const o of ["a", "b", "c", "d", "e", "f", "b"]) pushRecent({ domain: "fin", object: o });
    expect(readRecent().map((r) => r.object)).toEqual(["b", "f", "e", "d", "c"]);
  });
});

describe("AI status pill", () => {
  it("labels each connection state", () => {
    const base = { provider: "bedrock", model: "m", profile: "p", message: null };
    expect(aiPill({ ...base, state: "connected" }).label).toBe("AI: connected");
    expect(aiPill({ ...base, state: "sso_expired" }).label).toBe("AI: sign in to AWS");
    expect(aiPill({ ...base, state: "not_set_up" }).label).toBe("AI: not set up");
    expect(aiPill({ ...base, state: "failed" }).dot).toBe("bg-danger");
  });
});

describe("Command palette", () => {
  it("maps search hits to links", () => {
    const hit: SearchHit = { kind: "column", domain: "fin", object: "gl_account", column: "account_id", label: "account_id" };
    expect(hitToItem(hit)).toMatchObject({ group: "Columns", to: "#/objects/fin/gl_account/spec" });
    expect(hitToItem({ kind: "system", domain: "fin", system: "finance_ledger", label: "finance_ledger", detail: "cdc" }).to).toBe(
      "#/domains/fin/sources/finance_ledger",
    );
  });

  it("searches as you type and opens the chosen result with Enter", async () => {
    const hits: SearchHit[] = [
      { kind: "object", domain: "fin", system: "erp_core", object: "gl_journal_line", label: "gl_journal_line", detail: "erp_core · jdbc" },
      { kind: "object", domain: "fin", system: "erp_core", object: "gl_journal_header", label: "gl_journal_header", detail: null },
    ];
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(hits), { status: 200 }));
    const onClose = vi.fn();
    wrap(<CommandPalette open onClose={onClose} domain="fin" />);
    expect(screen.getByText("Onboard a source object")).toBeTruthy(); // actions before typing
    const input = screen.getByLabelText("Search the catalog");
    fireEvent.change(input, { target: { value: "gl_journal" } });
    expect(await screen.findByText("gl_journal_line")).toBeTruthy();
    expect(globalThis.fetch).toHaveBeenCalledWith("/api/search?q=gl_journal", expect.anything());
    fireEvent.keyDown(input, { key: "ArrowDown" });
    await act(async () => fireEvent.keyDown(input, { key: "Enter" }));
    expect(window.location.hash).toBe("#/objects/fin/gl_journal_header/spec");
    expect(onClose).toHaveBeenCalled();
  });
});
