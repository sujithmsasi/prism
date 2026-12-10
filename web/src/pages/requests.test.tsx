// @vitest-environment jsdom
// Requests (D134): routes, starting a request, the request page's stages, questions, flags and acceptance, and
// Settings > Jira and Confluence.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { crumbsFor } from "../App";
import { Markdown } from "../components/Markdown";
import { href, parseRoute } from "../router";
import type { ChangeRequest } from "../requestsApi";
import { RequestPage } from "./RequestPage";
import { RequestsPage } from "./RequestsPage";
import { WorkItemsSettingsPage } from "./WorkItemsSettings";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.location.hash = "";
});

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

type Handler = unknown | ((init?: RequestInit) => { status: number; body: unknown });
function mockFetch(routes: Record<string, Handler>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    const hit = Object.entries(routes).filter(([k]) => key.includes(k)).sort((a, b) => b[0].length - a[0].length)[0];
    if (!hit) return new Response("{}", { status: 404 });
    const value = hit[1];
    if (typeof value === "function") {
      const out = (value as (i?: RequestInit) => { status: number; body: unknown })(init);
      return new Response(JSON.stringify(out.body), { status: out.status });
    }
    return new Response(JSON.stringify(value), { status: 200 });
  });
}

const STAGES = [
  ["capture", "Capture", true],
  ["intent_review", "Intent review", true],
  ["spec", "Spec", true],
  ["plan", "Plan", false],
  ["build", "Build", false],
  ["verify", "Verify", false],
  ["review", "Review and evidence", false],
  ["live", "Live", false],
] as const;

function req(over: Partial<ChangeRequest> = {}): ChangeRequest {
  return {
    id: "REQ-1",
    domain: "fin",
    title: "Settled totals per merchant",
    stage: "capture",
    created: "2026-12-10T10:00:00+00:00",
    created_by: "engineer",
    updated: "2026-12-10T10:00:00+00:00",
    model: null,
    model_name: "settled_totals",
    layer: "mart",
    inputs: ["adyen_settlement_detail"],
    drafter: "rules",
    messages: [
      { id: 1, role: "person", author: "engineer", time: "2026-12-10T10:00:00+00:00", text: "I need settled totals" },
      { id: 2, role: "agent", author: "agent", time: "2026-12-10T10:00:01+00:00", text: "Here is a first intent.", notice: "AI analyst unavailable: No API key." },
    ],
    sources: [],
    questions: [
      { id: "Q1", topic: "timing", text: "How fresh must it be?", options: ["Hourly", "Daily, ready by 06:00 UTC"], why: "Sets the schedule.", answer: null, answered_by: null, time: null },
    ],
    assumptions: [{ id: "S1", text: "Starts from adyen_settlement_detail." }],
    files: { intent: [{ version: 1, author: "agent", actor_kind: "agent", time: "2026-12-10T10:00:01+00:00", note: "drafted by the request agent", drafter: "rules" }] },
    current: { intent: "# Intent: Settled totals\n\n## Problem\n> I need settled totals\n\n## Outcome\nA mart table `settled_totals`.", spec: null },
    accepted: {},
    flags: [],
    timeline: [{ time: "2026-12-10T10:00:00+00:00", actor: "engineer", actor_kind: "person", event: "created", detail: "new model" }],
    stages: STAGES.map(([id, title, built]) => ({ id, title, built, entered: id === "capture" ? "2026-12-10T10:00:00+00:00" : null })),
    can_accept: false,
    accept_block: "Submit the intent for review first.",
    ...over,
  };
}

describe("request routes", () => {
  it("parse and build the list, a change to a model and one request", () => {
    expect(parseRoute("#/requests/fin")).toEqual({ page: "requests", domain: "fin", model: null, story: null });
    expect(parseRoute(href.requests("fin", { model: "card_transaction" }))).toEqual({ page: "requests", domain: "fin", model: "card_transaction", story: null });
    expect(parseRoute(href.request("fin", "REQ-2"))).toEqual({ page: "request", domain: "fin", id: "REQ-2" });
    expect(crumbsFor(parseRoute("#/requests/fin/REQ-2"), null).map((c) => c.label)).toEqual(["fin", "Requests", "REQ-2"]);
    expect(crumbsFor(parseRoute("#/settings/jira-confluence"), null).map((c) => c.label)).toEqual(["Settings", "Jira and Confluence"]);
  });
});

describe("RequestsPage", () => {
  it("starts a request from the person's words and a Jira story", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests": [],
      "GET /api/work-items/stories": [{ key: "FIN-101", summary: "Daily settled totals per merchant", status: "To do" }],
      "POST /api/domains/fin/requests": { id: "REQ-7" },
    });
    wrap(<RequestsPage domain="fin" />);
    expect(await screen.findByText("No requests yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Start from Jira/ }));
    fireEvent.click(await screen.findByText("Daily settled totals per merchant"));
    fireEvent.change(screen.getByLabelText("Describe the need"), { target: { value: "for the morning check" } });
    fireEvent.click(screen.getByRole("button", { name: /Start request/ }));
    await waitFor(() => expect(window.location.hash).toBe("#/requests/fin/REQ-7"));
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ text: "for the morning check", model: null, story: "FIN-101" });
  });

  it("lists requests with their stage and what is open", async () => {
    mockFetch({
      "GET /api/domains/fin/requests": [
        { id: "REQ-2", title: "Card tokens for disputes", stage: "spec", stage_title: "Spec", created: "2026-12-10T10:00:00Z", created_by: "engineer", updated: null, model: null, model_name: "card_tokens", layer: "base", open_questions: 0, open_flags: 2, jira: "FIN-102" },
      ],
    });
    wrap(<RequestsPage domain="fin" />);
    expect(await screen.findByText("Card tokens for disputes")).toBeTruthy();
    expect(screen.getByText("2 flags to clear")).toBeTruthy();
    expect(screen.getByText(/FIN-102/)).toBeTruthy();
  });
});

describe("RequestPage", () => {
  it("shows the stages, the intent with its author, and answers a question with one click", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": req(),
      "POST /api/domains/fin/requests/REQ-1/questions/Q1": req({ questions: [{ ...req().questions[0], answer: "Hourly", answered_by: "engineer", time: "x" }] }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText("Settled totals per merchant")).toBeTruthy();
    const stages = screen.getByRole("list", { name: "Stages" });
    expect(stages.querySelector("[aria-current=step]")?.textContent).toContain("Capture");
    expect(stages.textContent).toContain("later");
    expect(screen.getByText("intent.md")).toBeTruthy();
    expect(screen.getByText("drafted by the request agent", { exact: false })).toBeTruthy();
    expect(screen.getByText("AI analyst unavailable: No API key.")).toBeTruthy();
    expect(screen.getByText("Starts from adyen_settlement_detail.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Hourly" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Open questions" })).toBeNull());
    const post = fetchMock.mock.calls.find(([u]) => String(u).includes("/questions/Q1"));
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ answer: "Hourly" });
  });

  it("lets a person correct the intent as a new version", async () => {
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": req(), "PUT /api/domains/fin/requests/REQ-1/files/intent": req() });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Correct it/ }));
    fireEvent.change(screen.getByLabelText("Edit intent.md"), { target: { value: "# Intent: mine" } });
    fireEvent.change(screen.getByLabelText("Change note"), { target: { value: "my words" } });
    fireEvent.click(screen.getByRole("button", { name: "Save as v2" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => i?.method === "PUT")).toBe(true));
    const put = fetchMock.mock.calls.find(([, i]) => i?.method === "PUT");
    expect(JSON.parse(String(put?.[1]?.body))).toEqual({ content: "# Intent: mine", note: "my words" });
  });

  it("blocks accepting the spec until the flags are cleared, and clears one with a decision", async () => {
    const spec = req({
      stage: "spec",
      files: { ...req().files, spec: [{ version: 1, author: "agent", actor_kind: "agent", time: "2026-12-10T11:00:00Z", note: "drafted from the accepted intent", drafter: "rules" }] },
      current: { intent: req().current.intent, spec: "# Spec: Settled totals\n\n## Acceptance\n| # | Given | When | Then |\n|---|---|---|---|\n| A1 | run | query | key unique |" },
      accepted: { intent: { by: "engineer", time: "2026-12-10T11:00:00Z", version: 1, self_accepted: true } },
      flags: [{ id: "F1", kind: "sensitive_columns", severity: "high", text: "Columns that look personal: paninfo.pan_token.", resolved_by: null, resolution: null, resolved_time: null }],
      accept_block: "Clear the open flags first: F1.",
    });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": spec, "POST /api/domains/fin/requests/REQ-1/flags/F1/resolve": spec });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findAllByText("spec.md")).length).toBeGreaterThan(0);
    expect(screen.getByRole("cell", { name: "key unique" })).toBeTruthy();
    expect((screen.getByRole("button", { name: /Accept spec.md/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Clear the open flags first: F1./)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Decision for F1"), { target: { value: "Token only" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/flags/F1/resolve"))).toBe(true));
  });

  it("after the spec, links to building the model", async () => {
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": req({ stage: "plan", can_accept: false, accept_block: "Plan is built in a later slice." }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const link = await screen.findByRole("link", { name: /Build it on the Models page/ });
    expect(parseRoute(link.getAttribute("href") ?? "")).toEqual({ page: "model", domain: "fin", model: "new", layer: "mart", prompt: "Settled totals per merchant" });
  });
});

describe("Markdown", () => {
  it("renders headings, quotes and tables as elements, never as HTML", () => {
    const { container } = render(<Markdown text={"# Title\n> quoted\n<img src=x onerror=alert(1)>\n| a | b |\n|---|---|\n| 1 | `2` |"} />);
    expect(container.querySelector("h2")?.textContent).toBe("Title");
    expect(container.querySelector("blockquote")?.textContent).toBe("quoted");
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("td code")?.textContent).toBe("2");
  });
});

describe("Settings > Jira and Confluence", () => {
  it("saves an MCP server for Jira and shows a failed test plainly", async () => {
    const view = {
      editable: true,
      jira: { mode: "mock", server_url: null, auth: "oauth", token_env: null, token_set: false },
      confluence: { mode: "mock", server_url: null, auth: "oauth", token_env: null, token_set: false },
    };
    const fetchMock = mockFetch({
      "GET /api/settings/work-items": view,
      "PUT /api/settings/work-items": { ...view, jira: { ...view.jira, mode: "mcp", server_url: "https://mcp.example.test" } },
      "POST /api/settings/work-items/jira/test": { ok: false, mode: "mcp", message: "This build of PRISM has no MCP client yet." },
    });
    wrap(<WorkItemsSettingsPage />);
    fireEvent.change(await screen.findByLabelText("Source", { selector: "#jira-mode" }), { target: { value: "mcp" } });
    fireEvent.change(screen.getByLabelText("MCP server URL", { selector: "#jira-url" }), { target: { value: "https://mcp.example.test" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => i?.method === "PUT")).toBe(true));
    const put = fetchMock.mock.calls.find(([, i]) => i?.method === "PUT");
    expect(JSON.parse(String(put?.[1]?.body))).toEqual({ jira: { mode: "mcp", server_url: "https://mcp.example.test", auth: "oauth", token_env: null } });
    fireEvent.click(screen.getAllByRole("button", { name: /Test/ })[0]);
    expect(await screen.findByText("This build of PRISM has no MCP client yet.")).toBeTruthy();
  });
});
