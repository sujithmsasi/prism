// @vitest-environment jsdom
// Requests (D134): routes, starting a request, the request page's stages, questions, flags and acceptance, and
// Settings > Jira and Confluence.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { crumbsFor } from "../App";
import { Markdown } from "../components/Markdown";
import { href, parseRoute } from "../router";
import type { ChangeReport, ChangeRequest } from "../requestsApi";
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
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ text: "for the morning check", model: null, story: "FIN-101", type: "new_asset" });
  });

  it("offers only the request types switched on, and says what each is for (D170)", async () => {
    const t = (id: string, label: string, enabled: boolean) => ({ id, label, use_for: `${label} is for this.`, enabled, steps: [], steps_label: "" });
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests": [],
      "GET /api/access": { request_types: [t("new_asset", "New asset", true), t("change", "Change", true), t("minor_fix", "Minor fix", false), t("emergency", "Emergency", true)] },
      "POST /api/domains/fin/requests": { id: "REQ-8" },
    });
    wrap(<RequestsPage domain="fin" model="card_daily" />);
    const select = (await screen.findByLabelText("Type")) as HTMLSelectElement;
    await waitFor(() => expect([...select.options].map((o) => o.value)).toEqual(["change", "emergency"]));
    expect(screen.getByLabelText("What this type is for").textContent).toBe("Change is for this.");
    fireEvent.change(select, { target: { value: "emergency" } });
    expect(screen.getByLabelText("What this type is for").textContent).toBe("Emergency is for this.");
    fireEvent.change(screen.getByLabelText("Describe the need"), { target: { value: "the load is broken" } });
    fireEvent.click(screen.getByRole("button", { name: /Start request/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body)).type).toBe("emergency");
  });

  it("a Minor fix at Capture goes straight to the engineer (D170)", async () => {
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": req({ type: "minor_fix", type_label: "Minor fix", assign: { source: "prism", current: null, next: { stage: "build", title: "Build", choices: [], default: null }, error: null, roles: {} } }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByRole("button", { name: /Send to the engineer/ })).toBeTruthy();
    expect(screen.getByText(/skips intent, spec and plan/)).toBeTruthy();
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
    expect(screen.getByLabelText("REQ-2 waiting for").textContent).toBe("Anyone allowed");
  });

  it("shows who each request waits for", async () => {
    mockFetch({
      "GET /api/domains/fin/requests": [
        { id: "REQ-3", title: "Daily totals", stage: "review", stage_title: "Review and evidence", created: "2026-12-10T10:00:00Z", created_by: "Data engineer", updated: null, model: null, model_name: "daily_totals", layer: "mart", open_questions: 0, open_flags: 1, jira: null, waiting_for: "Data steward" },
      ],
    });
    wrap(<RequestsPage domain="fin" />);
    expect(await screen.findByText("Waiting for")).toBeTruthy();
    expect(screen.getByLabelText("REQ-3 waiting for").textContent).toBe("Data steward");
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

  it("shows the request's AI use and links to its calls (D145)", async () => {
    const ai_use = { calls: 4, failed: 0, input_tokens: 2000, output_tokens: 1000, cache_read_tokens: 7000, cache_write_tokens: 0,
                     cache_share: 0.778, cost_usd: 0.031, cost_complete: true, latency_ms: 9000, used: 3, retried: 1, dropped: 0,
                     accepted: 3, sent_back: 0 };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": req({ ai_use }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const link = await screen.findByText("4 AI calls, 10,000 tokens, 78% from cache, about $0.03");
    expect(link.closest("a")?.getAttribute("href")).toBe("#/ai-use?request=fin%2FREQ-1");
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

  it("blocks accepting the spec until the flags are decided; keeping it as it is is one click", async () => {
    const spec = req({
      stage: "spec",
      files: { ...req().files, spec: [{ version: 1, author: "agent", actor_kind: "agent", time: "2026-12-10T11:00:00Z", note: "drafted from the accepted intent", drafter: "rules" }] },
      current: { intent: req().current.intent, spec: "# Spec: Settled totals\n\n## Acceptance\n| # | Given | When | Then |\n|---|---|---|---|\n| A1 | run | query | key unique |" },
      accepted: { intent: { by: "engineer", time: "2026-12-10T11:00:00Z", version: 1, self_accepted: true } },
      flags: [{ id: "F1", kind: "sensitive_columns", stage: "spec", severity: "high", text: "Columns that look personal: paninfo.pan_token.", resolved_by: null, resolution: null, resolved_time: null }],
      accept_block: "Clear the open flags first: F1.",
    });
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": spec,
      "POST /api/domains/fin/requests/REQ-1/flags/F1/resolve": spec,
      "POST /api/domains/fin/requests/REQ-1/send-back": spec,
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findAllByText("spec.md")).length).toBeGreaterThan(0);
    expect(screen.getByRole("cell", { name: "key unique" })).toBeTruthy();
    expect(screen.getByText(/A flag is a point a person must decide/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Accept spec.md/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Clear the open flags first: F1./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Keep as it is/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/flags/F1/resolve"))).toBe(true));
    const resolve = fetchMock.mock.calls.find(([u]) => String(u).includes("/flags/F1/resolve"));
    expect(JSON.parse(String(resolve?.[1]?.body))).toEqual({ text: "Kept as it is" });
    // A change at Spec waits in the queue, like Review: nothing goes to the agent until Send queued changes.
    fireEvent.click(screen.getByRole("button", { name: /Ask for a change/ }));
    fireEvent.change(screen.getByLabelText("Change for F1"), { target: { value: "drop the token" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to queue" }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/flags/F1/resolve")).length).toBe(2));
    const queued = fetchMock.mock.calls.filter(([u]) => String(u).includes("/flags/F1/resolve"))[1];
    expect(JSON.parse(String(queued?.[1]?.body))).toEqual({ text: "drop the token", change: true });
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/send-back"))).toBe(false);
  });

  it("at Spec, sends every queued change to the agent in one redraft, and marks a change sent with the last redraft", async () => {
    const files = { ...req().files, spec: [{ version: 2, author: "agent", actor_kind: "agent" as const, time: "2026-12-10T11:00:00Z", note: "redrafted with the reviewer's note", drafter: "rules" as const }] };
    const spec = req({
      stage: "spec", files, accepted: { intent: { by: "steward", time: "2026-12-10T11:00:00Z", version: 1, self_accepted: false } },
      current: { intent: req().current.intent, spec: "# Spec: x" },
      flags: [
        { id: "F1", kind: "sensitive_columns", stage: "spec", severity: "high", text: "Columns that look personal.", resolved_by: "steward", resolution: "Change sent to the agent: mask them", resolved_time: "x", carried: true, sent: true },
        { id: "F2", kind: "open_questions", stage: "spec", severity: "medium", text: "2 questions have no answer yet.", resolved_by: "steward", resolution: "Change: say which table", resolved_time: "x", change: "say which table" },
      ],
      accept_block: "Changes are queued on F2. Press Send queued changes to the agent to make them in one redraft, or undo them.",
    });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": spec, "POST /api/domains/fin/requests/REQ-1/send-back": spec });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Flag F1")).textContent).toContain("sent with the last redraft");
    expect(screen.getByText(/All queued changes go to the agent together/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Send 1 queued change to the agent" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/send-back"))).toBe(true));
  });

  it("at Spec, the person who started the request waits for someone else to accept it", async () => {
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": req({
        stage: "spec", viewer_waits: true, can_accept: false,
        files: { ...req().files, spec: [{ version: 1, author: "agent", actor_kind: "agent", time: "2026-12-10T11:00:00Z", note: "drafted from the accepted intent", drafter: "rules" }] },
        current: { intent: req().current.intent, spec: "# Spec: x" },
        flags: [{ id: "F1", kind: "sensitive_columns", stage: "spec", severity: "high", text: "Columns that look personal.", resolved_by: null, resolution: null, resolved_time: null }],
        accept_block: "You started this request, so someone else accepts spec.md. Ask a product owner or the data steward to sign in and accept it.",
      }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const note = await screen.findByLabelText("Waiting for another person");
    expect(note.textContent).toContain("Waiting for another person to accept spec.md");
    expect(note.textContent).toContain("someone else accepts spec.md");
    expect(screen.getByText("Another person decides these flags. You can read them here.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Accept spec.md/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Keep as it is/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Correct it/ })).toBeTruthy(); // the starter can still correct the draft
  });

  const later = (stage: ChangeRequest["stage"], over: Partial<ChangeRequest> = {}) =>
    req({
      stage,
      files: {
        ...req().files,
        build: [{ version: 1, author: "agent", actor_kind: "agent", time: "2026-12-10T12:00:00Z", note: "built from the accepted plan", drafter: "ai" }],
        "test-record": [{ version: 1, author: "agent", actor_kind: "agent", time: "2026-12-10T12:01:00Z", note: "verified the model draft", drafter: null }],
        review: [{ version: 1, author: "agent", actor_kind: "agent", time: "2026-12-10T12:02:00Z", note: "reviewed the build", drafter: "rules" }],
      },
      current: { intent: req().current.intent, build: "# Build: x\n\n```diff\n+ key: [merchant]\n```", "test-record": "# Test record: x" },
      build: { ok: true, model: "settled_totals", drafter: "ai", notice: null, error: null, time: "2026-12-10T12:00:00Z" },
      verify: {
        ok: true, error: null, row_count: 20, columns: ["merchant"], time: "2026-12-10T12:01:00Z", model: "settled_totals",
        results: [
          { id: "A1", text: "key unique", how: "test", check: "key_unique", status: "passed", message: "key is unique" },
          { id: "A2", text: "ready by 06:00", how: "person", check: "look at the schedule", status: "not_observed", message: "waits for a person to look and confirm" },
        ],
      },
      durations: { capture: 120, spec: 30, build: 5 },
      can_accept: false,
      accept_block: "A person confirms A2 first.",
      ...over,
    });

  it("in Verify, shows each line's result and lets a person confirm what a machine cannot check", async () => {
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("verify"), "POST /api/domains/fin/requests/REQ-1/checks/A2": later("verify") });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText("Acceptance checks")).toBeTruthy();
    expect(screen.getByLabelText("Check A1").textContent).toContain("PASS");
    expect(screen.getByLabelText("Check A2").textContent).toContain("NOT OBSERVED");
    expect(screen.getByText(/Capture 2m · Spec 30s · Build 5s/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Send to review/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Note for A2"), { target: { value: "Scheduled for 05:30 UTC" } });
    fireEvent.click(screen.getByRole("button", { name: /It holds/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/checks/A2"))).toBe(true));
    const post = fetchMock.mock.calls.find(([u]) => String(u).includes("/checks/A2"));
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ result: "passed", note: "Scheduled for 05:30 UTC" });
  });

  const PEOPLE = [
    { id: "admin", name: "Platform admin", role: "admin" },
    { id: "steward", name: "Data steward", role: "steward" },
  ];

  it("Submit for review names who accepts the intent, a data steward first (D152)", async () => {
    const r = req({ assign: { source: "prism", current: null, next: { stage: "intent_review", title: "Intent review", choices: PEOPLE, default: "Data steward" }, error: null, roles: {} } });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": r, "POST /api/domains/fin/requests/REQ-1/submit": r });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const pick = (await screen.findByLabelText("Who will accept intent.md?")) as HTMLSelectElement;
    expect(pick.value).toBe("Data steward");
    expect([...pick.options].map((o) => o.textContent)).toContain("Anyone allowed (no one named)");
    fireEvent.change(pick, { target: { value: "Platform admin" } });
    fireEvent.click(screen.getByRole("button", { name: /Submit for review/ }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/requests/REQ-1/submit"));
      expect(call && JSON.parse(String((call[1] as RequestInit).body))).toEqual({ assignee: "Platform admin" });
    });
  });

  it("names who the stage is with, says others wait for them, and lets the namer change the person", async () => {
    const r = req({
      stage: "intent_review", viewer_waits: true, can_accept: false, waiting_for: "Data steward", can_reassign: true,
      accept_block: "This stage is with Data steward. Only Data steward can decide its flags, send it back or accept it.",
      assign: { source: "prism", current: { stage: "intent_review", title: "Intent review", choices: PEOPLE, user: "Data steward", by: "Data engineer", time: "2026-12-13T04:00:00Z" }, next: { stage: "spec", title: "Spec", choices: PEOPLE, default: "Data steward" }, error: null, roles: {} },
    });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": r, "POST /api/domains/fin/requests/REQ-1/assign": r });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const note = await screen.findByLabelText("Waiting for another person");
    expect(note.textContent).toContain("Waiting for Data steward");
    const bar = screen.getByLabelText("Who this stage is with");
    expect(bar.textContent).toContain("With Data steward, who will accept intent.md.");
    expect(bar.textContent).toContain("Named by Data engineer");
    fireEvent.click(screen.getByRole("button", { name: /Change person/ }));
    fireEvent.change(screen.getByLabelText("Who takes it?"), { target: { value: "Platform admin" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/requests/REQ-1/assign"));
      expect(call && JSON.parse(String((call[1] as RequestInit).body))).toEqual({ user: "Platform admin" });
    });
  });

  it("in Verify, says why Send to review is off and lets the agent write example tests", async () => {
    const v = later("verify", { questions: [{ id: "Q1", text: "Which amount?", options: ["Net"], why: "", answer: null }] } as Partial<ChangeRequest>);
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": v, "POST /api/domains/fin/requests/REQ-1/examples": v });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const why = await screen.findByLabelText("Why Send to review is off");
    expect(why.textContent).toContain("A2 (not checked yet)");
    expect(screen.getByLabelText("Next step").textContent).toContain("Check A2");
    expect(screen.getByText(/Waiting for you/)).toBeTruthy();
    window.localStorage.removeItem("prism.request.sidePanel");
    fireEvent.click(screen.getByRole("button", { name: "Show the conversation panel" }));
    window.localStorage.removeItem("prism.request.sidePanel");
    expect(screen.getByText(/1 question left open when the intent was accepted/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Net" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Write example tests/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/requests/REQ-1/examples"))).toBe(true));
  });

  it("in Verify, a failing example shows only the tested columns, with the wrong value marked (D173, D203)", async () => {
    const v = later("verify", {
      verify: {
        ok: true, error: null, row_count: 3, columns: ["psp_reference"], time: "2026-12-21T07:06:00Z", model: "payment_gateway_base",
        results: [
          { id: "A2", text: "Every source column appears", how: "test", check: "all_source_columns_present", status: "failed",
            message: "example all_source_columns_present: 1 of the 1 expected row is not in what the model gave",
            samples: [{ expected: { psp_reference: "P1", arp_company_account: "CoA" } }, { actual: { psp_reference: "P1", arp_company_account: null } }],
            compare: [{ expected: { psp_reference: "P1", arp_company_account: "CoA" }, closest: { psp_reference: "P1", arp_company_account: null },
                        differs: [{ column: "arp_company_account", expected: "CoA", actual: null }], same: 1 }] },
        ],
      },
    } as Partial<ChangeRequest>);
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": v });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const diff = await screen.findByLabelText("What differs for A2");
    expect(within(diff).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Row", "psp_reference", "arp_company_account"]);
    expect(within(diff).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual(["Test expectsP1CoA", "SQL gaveP1blank (wrong)"]);
    expect(screen.getByText("Full rows (2)")).toBeTruthy();
  });

  it("in Verify, keeps a line only the agent's own example checks in view until a person reads it (D162)", async () => {
    const example = { name: "refund_is_negative", description: "A refund of 25.50 gives -25.50.", match: "exact" as const,
      inputs: { txn: [{ transaction_id: 1, amount: "25.50" }] }, expect: [{ transaction_id: 1, signed_amount: "-25.50" }] };
    const v = later("verify", {
      can_accept: true, accept_block: null,
      verify: {
        ok: true, error: null, row_count: 20, columns: ["merchant"], time: "2026-12-10T12:01:00Z", model: "settled_totals",
        results: [
          { id: "A1", text: "key unique", how: "test", check: "key_unique", status: "passed", message: "key is unique" },
          { id: "A2", text: "refunds are negative", how: "person", check: "look", status: "passed", message: "example refund_is_negative: 1 rows match. Only the agent's own example checks this line.",
            agent_only: ["refund_is_negative"], agent_examples: [example] },
        ],
      },
    } as Partial<ChangeRequest>);
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": v, "POST /api/domains/fin/requests/REQ-1/examples/refund_is_negative/read": v });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Next step")).textContent).toContain("Read the agent's example rows for A2");
    expect(screen.getByText(/2 pass · 0 fail · 0 waiting · 1 checked only by the agent/)).toBeTruthy();
    const box = screen.getByLabelText("Agent examples for A2");
    expect(box.textContent).toContain('"signed_amount":"-25.50"');
    expect(box.textContent).toContain("The output must be exactly these rows");
    fireEvent.click(screen.getByRole("button", { name: /I read it/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/examples/refund_is_negative/read"))).toBe(true));
  });

  it("in Verify, Send back to Build asks for plain words with an example, not SQL", async () => {
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("verify") });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Why Send to review is off")).textContent).toContain("You do not need to know SQL");
    fireEvent.click(screen.getByRole("button", { name: /Send back to Build/ }));
    expect((screen.getByLabelText("Send back to Build") as HTMLInputElement).placeholder).toBe("What is wrong? Say it in your own words");
    expect(screen.getByText(/as you would tell a colleague/).textContent).toContain("Payments without a card are missing");
  });

  it("in Verify, an Emergency's button says Make it live and that a lead reviews it later (D170)", async () => {
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("verify", { type: "emergency", type_label: "Emergency", review_within_days: 2, accept_block: null, can_accept: true }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByRole("button", { name: /^Make it live$/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Send to review/ })).toBeNull();
    expect(screen.getByText(/This publishes the model in PRISM\. A lead reviews it within 2 days\./)).toBeTruthy();
    expect(screen.getByLabelText("Why Make it live is off").textContent).toContain("Make it live stays off");
  });

  it("in Build, links to the model draft and shows the diff in build.md", async () => {
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("build", { can_accept: true, accept_block: null }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const link = await screen.findByRole("link", { name: /Edit on the Models page/ });
    expect(link.getAttribute("href")).toBe("#/models/fin/settled_totals");
    expect(screen.getByText("+ key: [merchant]")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Mark build ready/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("in Build, keeps Mark build ready off while the build made no model, and says the step is the engineer's", async () => {
    const block = "The build made no model (The request names no loaded inputs; name them in a note and rebuild). Press Rebuild with a note and say what to change.";
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("build", { can_accept: false, accept_block: block }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const button = (await screen.findByRole("button", { name: /Mark build ready/ })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText(new RegExp("The build made no model")).textContent).toContain("Rebuild with a note");
    expect(screen.getByLabelText("Whose step").textContent).toContain("for the engineer who builds the model");
  });

  it("in Build, shows what changed, who reads the model and every test traced to its acceptance line", async () => {
    const report: ChangeReport = {
      model: "settled_totals", time: "2026-12-10T12:00:00Z", new: false, error: null,
      sql_diff: ["--- published", "+++ draft", "-  txn.status,", "+  txn.amount AS gross_amount"], spec_diff: ["-a", "+b"],
      inputs: [{ alias: "txn", rows: 20, source: "synthetic" }],
      before: { rows: 20, columns: [{ name: "status", type: "string" }] }, after: { rows: 20, columns: [{ name: "gross_amount", type: "decimal(18,2)" }] },
      rows: { compared: true, added: 0, removed: 0, changed: 7, unchanged: 13, changed_columns: [{ name: "signed_amount", rows: 7 }] },
      columns: { added: ["gross_amount"], removed: ["status"], type_changed: [] },
      impact: { downstream: [{ kind: "model", name: "card_summary", uses_removed: ["status"], uses_changed: [] }], note: "Readers outside PRISM are not known." },
      tests: [
        { name: "key_unique", kind: "model test", covers: ["A1"], why: "one row per key (merchant)", runs: "every Run locally", check: "key_unique", status: "passed" },
        { name: "req1_a2", kind: "model rule from this request", covers: ["A2"], why: "REQ-1 A2: amounts never null", runs: "every Run locally", check: "NOT (amount IS NULL)", status: "failed" },
        { name: "A3", kind: "person", covers: ["A3"], why: "ready by 06:00", runs: "a person, in Verify", check: "look", status: "not_observed" },
        { name: "old_rule", kind: "example", covers: [], why: "one row per event", runs: "every Run locally", check: "old_rule", status: "failed", written_by: "agent", read_by: "engineer", earlier: true, request: "REQ-5" },
      ],
    };
    const built = later("build", { build: { ok: true, model: "settled_totals", drafter: "rules", notice: null, error: null, time: "x", report }, can_accept: true, accept_block: null });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": built, "POST /api/domains/fin/requests/REQ-1/report": built });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText("What this build changed")).toBeTruthy();
    expect(screen.getByText("20 before, 20 after")).toBeTruthy();
    expect(screen.getByText("0 new · 0 gone · 7 changed · 13 same")).toBeTruthy();
    expect(screen.getByText("+ gross_amount")).toBeTruthy();
    expect(screen.getByText("uses removed status")).toBeTruthy();
    const table = screen.getByRole("table", { name: "Tests for this build" });
    expect(table.textContent).toContain("req1_a2");
    expect(table.textContent).toContain("A2");
    expect(table.textContent).toContain("every Run locally");
    // Another request's example runs as a model test and says it checks none of this request's lines (D173).
    expect(table.textContent).toContain("written for REQ-5; runs as a model test, checks none of this request's lines");
    expect(screen.getByText(/SQL changes \(2 lines\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/requests/REQ-1/report"))).toBe(true));
  });

  it("offers the change report on a build made before it existed", async () => {
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("build", { can_accept: true, accept_block: null }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByRole("button", { name: /Show what changed and run the tests/ })).toBeTruthy();
  });

  it("offers to draft the stage file when a request reached a stage before the agent wrote it", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": req({ stage: "plan", can_accept: false, accept_block: "The agent has not written plan.md for this stage yet." }),
      "POST /api/domains/fin/requests/REQ-1/draft": req({ stage: "plan" }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Draft plan.md/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/requests/REQ-1/draft"))).toBe(true));
  });

  it("a check that only warns says so plainly, links to the model and keeps it as a warning in one click", async () => {
    const flag = {
      id: "F5", kind: "review_finding", stage: "review" as const, severity: "medium" as const, rule: "card_number_is_masked", model: "card_daily",
      text: "The check card_number_is_masked makes sure: Card numbers are hidden. The agent added it. It is not in your request. Right now it only warns.",
      resolved_by: null, resolution: null, resolved_time: null,
    };
    const open = later("review", { flags: [flag], accept_block: "Clear the open flags first: F5." });
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": open,
      "POST /api/domains/fin/requests/REQ-1/flags/F5/resolve": later("review", { flags: [{ ...flag, resolved_by: "engineer", resolution: "Kept it as a warning", resolved_time: "x" }] }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const link = await screen.findByRole("link", { name: "See this check on the model page" });
    expect(link.getAttribute("href")).toBe("#/models/fin/card_daily");
    expect(screen.getByLabelText("What the choices do").textContent).toContain("Keep as it is: nothing changes.");
    fireEvent.click(screen.getByRole("button", { name: /Keep it as a warning/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/flags/F5/resolve"))).toBe(true));
    const resolve = fetchMock.mock.calls.find(([u]) => String(u).includes("/flags/F5/resolve"));
    expect(JSON.parse(String(resolve?.[1]?.body))).toEqual({ text: "Kept it as a warning" });
  });

  it("shows the agent's suggestion on a serious finding and queues it in one click", async () => {
    const flag = {
      id: "F12", kind: "review_finding", stage: "review" as const, severity: "high" as const,
      text: "Nothing removes repeated `adyen_payment_report` rows.", suggestion: "Keep the latest adyen_payment_report row per psp_reference.",
      resolved_by: null, resolution: null, resolved_time: null,
    };
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("review", { flags: [flag] }),
      "POST /api/domains/fin/requests/REQ-1/flags/F12/use": later("review", { flags: [{ ...flag, resolved_by: "engineer", resolution: "Change", change: flag.suggestion }] }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const box = await screen.findByLabelText("Suggestion for F12");
    expect(box.textContent).toContain("Agent suggests: Keep the latest adyen_payment_report row per psp_reference.");
    fireEvent.click(screen.getByRole("button", { name: "Use this suggestion" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/flags/F12/use"))).toBe(true));
    const use = fetchMock.mock.calls.find(([u]) => String(u).includes("/flags/F12/use"));
    expect(use?.[1]?.method).toBe("POST");
  });

  it("in Build, shows the agent's one review with Use all suggestions and a setting change made at once (D168)", async () => {
    const rule = {
      id: "F1", kind: "review_finding", stage: "build" as const, severity: "medium" as const,
      text: "The check settled_not_null only warns.", suggestion: "Make settled_not_null stop the run.",
      fix: { kind: "rule_stops_run", rule: "settled_not_null" }, resolved_by: null, resolution: null, resolved_time: null,
    };
    const dedupe = {
      id: "F2", kind: "review_finding", stage: "build" as const, severity: "medium" as const,
      text: "Nothing removes repeated rows.", suggestion: "Keep the latest row per psp_reference.",
      resolved_by: null, resolution: null, resolved_time: null,
    };
    const built = later("build", { flags: [rule, dedupe], can_accept: false, accept_block: null });
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": built,
      "POST /api/domains/fin/requests/REQ-1/flags/use-all": built,
      "POST /api/domains/fin/requests/REQ-1/flags/F1/use": built,
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText("The agent's review of the build")).toBeTruthy();
    expect(screen.getByText(/Review shows your decisions and does not ask them again/)).toBeTruthy();
    expect(screen.getByText(/PRISM makes it at once/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Make this change now" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/flags/F1/use"))).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Use all suggestions" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/flags/use-all"))).toBe(true));
  });

  it("after approval, the engineer sees Make it live and others wait (D169)", async () => {
    const approved = later("review", {
      releasing: true, approved: { by: "Data engineering lead", time: "2026-12-20T10:00:00Z", version: 1 }, waiting_for: "Data engineer",
      can_accept: true, accept_block: null, viewer_is_author: true, viewer_waits: false,
    });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": approved, "POST /api/domains/fin/requests/REQ-1/accept": approved });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const card = await screen.findByLabelText("Make it live");
    expect(card.textContent).toContain("Data engineering lead approved it.");
    expect(screen.queryByLabelText("Review pending")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Make it live/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => String(u).includes("/accept") && i?.method === "POST")).toBe(true));
    cleanup();
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": { ...approved, can_accept: false, viewer_is_author: false, viewer_waits: true, accept_block: "This request is approved. It is with Data engineer, who makes it live." },
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText("Approved. Waiting for Data engineer to make it live")).toBeTruthy();
  });

  it("at Review with an engineer named, the lead's button reads Approve (D169)", async () => {
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("review", { can_accept: true, accept_block: null, assignees: { engineer: { user: "Data engineer", by: "lead", time: "x" } } }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByRole("button", { name: /^Approve$/ })).toBeTruthy();
    expect(screen.getByText(/Next, Data engineer makes it live/)).toBeTruthy();
  });

  it("a live emergency fix asks a lead to review it, and skipped steps are marked (D170)", async () => {
    const stages = later("live").stages.map((s) => (["intent_review", "spec", "plan", "review"].includes(s.id) ? { ...s, skipped: true } : s));
    const live = later("live", {
      type: "emergency", type_label: "Emergency", stages, late_review: { due: "2026-12-22T10:00:00+00:00", done: null },
      live: { model: "settled_totals", version: 3, by: "Data engineer", time: "2026-12-20T10:00:00Z", pull_request: null },
    });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": live, "POST /api/domains/fin/requests/REQ-1/late-review": live });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText(/Emergency fix: a lead must review it by/)).toBeTruthy();
    expect(screen.getAllByText("Emergency").length).toBeGreaterThan(0);
    expect(screen.getByLabelText("Stages").textContent).toContain("(an Emergency leaves out this step)");
    fireEvent.click(screen.getByRole("button", { name: /Mark it as reviewed/ }));
    fireEvent.change(await screen.findByPlaceholderText(/What did you check/), { target: { value: "The load is right again." } });
    fireEvent.click(screen.getByRole("button", { name: /Mark it as reviewed/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/late-review"))).toBe(true));
  });

  it("says when PRISM could not make a setting change (D168)", async () => {
    const flag = {
      id: "F7", kind: "review_finding", stage: "build" as const, severity: "medium" as const, text: "The check gone_rule only warns.",
      suggestion: "Make gone_rule stop the run.", fix_error: "PRISM could not make this change: the check gone_rule is not in model card_daily",
      resolved_by: null, resolution: null, resolved_time: null,
    };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("build", { flags: [flag] }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("F7 not made")).textContent).toContain("Use the suggestion again to send it to Build.");
    expect(screen.getByRole("button", { name: "Use this suggestion" })).toBeTruthy();
  });

  it("in Review, a point decided in Build says so and is not asked again (D168)", async () => {
    const kept = {
      id: "F4", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "A warn-only check.",
      resolved_by: "engineer", resolution: "Kept it as a warning", resolved_time: "x", carried: true, decided_in: "build" as const,
    };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("review", { flags: [kept] }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText(/\(decided in Build\)/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Use all suggestions" })).toBeNull();
  });

  it("in Build, says what the agent did with each change it was sent, and marks flags sent to Build", async () => {
    const build = {
      ok: true, model: "card_daily", drafter: "ai" as const, notice: null, error: null, time: "2026-12-12T06:00:00+00:00",
      changes: [
        { change: "F9: cast created_at as timestamp_ntz", done: "already" as const, how: "CAST AS TIMESTAMP has no time zone; Spark runs it as TIMESTAMP_NTZ." },
        { change: "F12: dedupe adyen_payment_report rows", done: "yes" as const, how: "Kept the latest row per psp_reference." },
        { change: "F13: add a refund column", done: "no" as const, how: "The inputs have no refund field." },
      ],
    };
    const sent = { id: "F9", kind: "review_finding", stage: "review" as const, severity: "high" as const, text: "created_at is not in UTC.", resolved_by: "engineer", resolution: "Change: cast created_at as timestamp_ntz", change: "cast created_at as timestamp_ntz", resolved_time: "x" };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("build", { build, flags: [sent] }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const list = await screen.findByLabelText("Changes in this build");
    expect(list.textContent).toContain("Already in place");
    expect(list.textContent).toContain("Spark runs it as TIMESTAMP_NTZ");
    expect(list.textContent).toContain("Made");
    expect(list.textContent).toContain("Not made");
    fireEvent.click(screen.getByText(/flags decided at earlier stages/));
    expect(screen.getByText("sent to Build")).toBeTruthy();
  });

  it("locks Review for the person who wrote the request and says review is pending", async () => {
    const flags = [
      { id: "F3", kind: "review_finding", stage: "review" as const, severity: "high" as const, text: "Card-like columns.", resolved_by: null, resolution: null, resolved_time: null },
      { id: "F4", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "A warn-only check.", resolved_by: "steward", resolution: "Kept it as a warning", resolved_time: "x" },
    ];
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("review", {
        flags, authors: ["engineer"], viewer_is_author: true, can_accept: false,
        accept_block: "You wrote this request or one of its files, so another person reviews and approves it.",
      }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Review pending")).textContent).toContain("Review is locked for you");
    expect(screen.getByText("The reviewer decides these flags. You can read them here.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Approve and publish/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Ask for a change/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Undo F4" })).toBeNull();
    expect(screen.getByLabelText("Flag F4").textContent).toContain("steward decided: Kept it as a warning");
  });

  it("says why a request is back in review, keeps earlier decisions and marks new points", async () => {
    const old = { id: "F3", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "A warn-only check.", resolved_by: "steward", resolution: "Kept it as a warning", resolved_time: "x" };
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("review", {
        flags: [
          { ...old, id: "F9", carried: true, new: false },
          { id: "F10", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "A new column has no description.", resolved_by: null, resolution: null, resolved_time: null, new: true },
        ],
        review_rounds: [{ round: 1, time: "2026-12-12T07:00:00+00:00", by: "steward", changes: ["F4: drop pan_token", "F5: make the check stop the run"], flags: [old] }],
      }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const box = await screen.findByLabelText("Back in review");
    expect(box.textContent).toContain("Back in review, round 2. In round 1, steward sent 2 changes to Build");
    expect(box.textContent).toContain("F4: drop pan_token");
    expect(screen.getByLabelText("Flag F9").textContent).toContain("steward decided: Kept it as a warning (kept from the last time)");
    expect(screen.getByLabelText("Flag F10").textContent).toContain("new");
    expect(screen.getByLabelText("Flag F9").textContent).not.toContain("new");
  });

  it("in a later review, says which asked changes the build did not make and links the finding to the change", async () => {
    const asked = { id: "F14", kind: "review_finding", stage: "review" as const, severity: "high" as const, text: "has_bcmc_iban_bic is missing.", resolved_by: "steward", resolution: "Change: Add `has_bcmc_iban_bic`", resolved_time: "x", change: "Add `has_bcmc_iban_bic`" };
    const base = later("review");
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("review", {
        build: { ...base.build!, changes: [
          { change: "Add `has_bcmc_iban_bic`", done: "no", how: "The agent said it made this, but `has_bcmc_iban_bic` is not in the new model." },
          { change: "Keep one row per pan_id", done: "yes", how: "Changed the window." },
        ] },
        flags: [
          { id: "F30", kind: "review_finding", stage: "review" as const, severity: "high" as const, text: "The SQL does not produce has_bcmc_iban_bic.", resolved_by: null, resolution: null, resolved_time: null, new: true, asked_before: "F14", asked_result: "Not made: The agent said it made this, but `has_bcmc_iban_bic` is not in the new model." },
          { id: "F31", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "In this build the agent added 2 new checks that only warn: a; b.", resolved_by: null, resolution: null, resolved_time: null, new: true, rules: ["a", "b"] },
        ],
        review_rounds: [{ round: 1, time: "2026-12-12T07:00:00+00:00", by: "steward", changes: ["F14: Add `has_bcmc_iban_bic`", "F16: Keep one row per pan_id"], flags: [asked] }],
      }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const box = await screen.findByLabelText("Back in review");
    expect(box.textContent).toContain("every change is reviewed before it goes live");
    expect(screen.getByLabelText("What the build did").textContent).toContain("1 of 2 changes were not made or not sure");
    expect(screen.getByLabelText("F30 asked before").textContent).toContain("You asked for this in the last round (F14). The build says: Not made");
    expect(screen.getByLabelText("Flag F31").textContent).toContain("2 new checks");
  });

  it("asks before deleting, says what goes and can remove the model draft too", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("verify"),
      "GET /api/domains/fin/requests/REQ-1/delete-plan": {
        id: "REQ-1", stage: "verify", allowed: true, reason: null, model_draft: { model: "card_daily", new: true },
        removes: ["The request REQ-1, its conversation and its timeline.", "Its files: intent.md, spec.md."],
        keeps: ["The model draft card_daily, unless you choose to remove it."],
      },
      "DELETE /api/domains/fin/requests/REQ-1": { id: "REQ-1", deleted: true },
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete request" }));
    const box = await screen.findByRole("dialog", { name: "Delete REQ-1?" });
    expect(box.textContent).toContain("This removes, and it cannot be undone:");
    expect(box.textContent).toContain("Its files: intent.md, spec.md.");
    expect(fetchMock.mock.calls.some(([u, i]) => i?.method === "DELETE" && String(u).includes("/requests/REQ-1"))).toBe(false);
    fireEvent.click(screen.getByLabelText(/Remove it too/));
    fireEvent.click(screen.getByRole("button", { name: /Delete REQ-1/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => i?.method === "DELETE" && String(u).includes("model_draft=remove"))).toBe(true));
  });

  it("offers Archive, not Delete, for a Live request", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("live"),
      "GET /api/domains/fin/requests/REQ-1/delete-plan": {
        id: "REQ-1", stage: "live", allowed: false, model_draft: null, removes: [], keeps: [],
        reason: "REQ-1 is live. Its files are the record of what was published, so it cannot be deleted.",
      },
      "POST /api/domains/fin/requests/REQ-1/archive": later("live", { archived: { by: "engineer", time: "x" } } as never),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Archive request" }));
    const box = await screen.findByRole("dialog", { name: "Archive REQ-1?" });
    expect(box.textContent).toContain("cannot be deleted");
    expect(screen.queryByRole("button", { name: /Delete REQ-1/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Archive REQ-1" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/archive"))).toBe(true));
  });

  it("rolls back a Live request through a new request, after saying what happens and asking why", async () => {
    const live = { model: "settled_totals", by: "steward", time: "x", version: 3, pull_request: null, overrides: [] };
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("live", { live } as never),
      "GET /api/domains/fin/requests/REQ-1/rollback-plan": { id: "REQ-1", model: "settled_totals", from_version: 3, to_version: 2, allowed: true, reason: null },
      "POST /api/domains/fin/requests/REQ-1/rollback": req({ id: "REQ-2", stage: "build" }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Roll back" }));
    const box = await screen.findByRole("dialog", { name: "Roll back REQ-1?" });
    expect(box.textContent).toContain("puts back version 2 of settled_totals");
    expect(box.textContent).toContain("Someone who did not start the roll back approves it.");
    const start = screen.getByRole("button", { name: /Start the roll back/ }) as HTMLButtonElement;
    expect(start.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Why roll back"), { target: { value: "refund totals went wrong" } });
    fireEvent.click(start);
    await waitFor(() => expect(window.location.hash).toBe("#/requests/fin/REQ-2"));
    const call = fetchMock.mock.calls.find(([u, i]) => i?.method === "POST" && String(u).endsWith("/rollback"));
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ text: "refund totals went wrong" });
  });

  it("says plainly when a Live request cannot be rolled back", async () => {
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("live", { live: { model: "card_daily", by: "steward", time: "x", version: 1, pull_request: null } } as never),
      "GET /api/domains/fin/requests/REQ-1/rollback-plan": {
        id: "REQ-1", model: "card_daily", from_version: 1, to_version: null, allowed: false,
        reason: "This request made a new model, so there is no earlier version.",
      },
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Roll back" }));
    const box = await screen.findByRole("dialog", { name: "Roll back REQ-1?" });
    expect(box.textContent).toContain("no earlier version");
    expect(screen.queryByRole("button", { name: /Start the roll back/ })).toBeNull();
  });

  it("a roll back request says what it puts back, and the original points to it", async () => {
    mockFetch({
      "GET /api/domains/fin/requests/REQ-2": req({ id: "REQ-2", stage: "build", rollback: { of: "REQ-1", model: "settled_totals", from_version: 3, to_version: 2, reason: "refund totals went wrong" } }),
    });
    const first = wrap(<RequestPage domain="fin" id="REQ-2" />);
    const note = await screen.findByLabelText("Roll back request");
    expect(note.textContent).toContain("settled_totals goes from version 3 back to version 2");
    expect(note.textContent).toContain("refund totals went wrong");
    expect(screen.getByRole("link", { name: "Open REQ-1" }).getAttribute("href")).toBe("#/requests/fin/REQ-1");
    first.unmount();
    vi.restoreAllMocks();
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("live", { rolled_back_by: "REQ-2", live: { model: "settled_totals", by: "steward", time: "x", version: 3, pull_request: null } } as never),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Rolled back")).textContent).toContain("REQ-2 rolls back this request.");
    expect(screen.queryByRole("button", { name: "Roll back" })).toBeNull();
  });

  it("opened again while PRISM works on the request, shows the work, keeps the buttons off and shows the result (D172)", async () => {
    const flags = [
      { id: "F3", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "Totals use gross amounts.", resolved_by: "engineer", resolution: "Change: use net amounts", resolved_time: "x", change: "use net amounts" },
    ];
    const working = { action: "send_back", label: "Sending the changes back and building again", by: "engineer", since: "2026-12-21T07:02:52+00:00" };
    let gets = 0;
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": () => {
        gets += 1;
        return { status: 200, body: gets === 1 ? later("review", { flags, working }) : later("build", { working: null }) };
      },
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const status = await screen.findByRole("status", { name: "Agent working" });
    expect(status.textContent).toContain("PRISM is still working on this request");
    expect(status.textContent).toContain("Sending the changes back and building again");
    expect(status.textContent).toContain("engineer");
    const send = screen.getByRole("button", { name: /Send 1 queued change to Build/ }) as HTMLButtonElement;
    expect(send.closest("fieldset")?.disabled || send.disabled).toBe(true);
    // The page asks again until the work is done, then shows the new state.
    await waitFor(() => expect(screen.queryByRole("status", { name: "Agent working" })).toBeNull(), { timeout: 5000 });
    expect(screen.queryByRole("button", { name: /queued change/ })).toBeNull();
  });

  it("when an action is refused, reads the request again so the page shows the latest state (D172)", async () => {
    const flags = [
      { id: "F3", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "Totals use gross amounts.", resolved_by: "engineer", resolution: "Change: use net amounts", resolved_time: "x", change: "use net amounts" },
    ];
    let gets = 0;
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": () => {
        gets += 1;
        return { status: 200, body: gets === 1 ? later("review", { flags }) : later("build") };
      },
      "POST /api/domains/fin/requests/REQ-1/send-back": () => ({ status: 409, body: { detail: "There is nothing to send." } }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Send 1 queued change to Build/ }));
    expect(await screen.findByText(/There is nothing to send/)).toBeTruthy();
    await waitFor(() => expect(gets).toBeGreaterThan(1));
    await waitFor(() => expect(screen.queryByRole("button", { name: /queued change/ })).toBeNull());
  });

  it("in Review, queues flag changes, undoes a decision and sends every queued change to Build at once", async () => {
    const flags = [
      { id: "F3", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "Totals use gross amounts.", resolved_by: null, resolution: null, resolved_time: null },
      { id: "F4", kind: "review_finding", stage: "review" as const, severity: "medium" as const, text: "No test for refunds.", resolved_by: "engineer", resolution: "Kept the draft's choice", resolved_time: "x" },
    ];
    const open = later("review", { flags, accept_block: "Clear the open flags first: F3." });
    const queued = later("review", {
      flags: [{ ...flags[0], resolved_by: "engineer", resolution: "Change: use net amounts", change: "use net amounts" }, flags[1]],
      accept_block: "Changes are queued on F3: 'Send queued changes to Build' sends them in one rebuild, or undo them.",
    });
    let release: () => void = () => {};
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": open,
      "POST /api/domains/fin/requests/REQ-1/flags/F3/resolve": queued,
      "POST /api/domains/fin/requests/REQ-1/flags/F4/reopen": open,
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText(/When every flag is decided/)).toBeTruthy();
    // Older requests stored "Kept the draft's choice"; it reads the new, plain way.
    expect(screen.getByLabelText("Flag F4").textContent).toContain("engineer decided: Kept as it is");
    // A decided flag can be undone until the stage is accepted.
    fireEvent.click(screen.getByRole("button", { name: "Undo F4" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/flags/F4/reopen"))).toBe(true));
    // A change in Review is queued, not built straight away.
    fireEvent.click(screen.getByRole("button", { name: /Ask for a change/ }));
    fireEvent.change(screen.getByLabelText("Change for F3"), { target: { value: "use net amounts" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to queue" }));
    await waitFor(() => expect(screen.getByLabelText("Flag F3").textContent).toContain("change queued"));
    const resolve = fetchMock.mock.calls.find(([u]) => String(u).includes("/flags/F3/resolve"));
    expect(JSON.parse(String(resolve?.[1]?.body))).toEqual({ text: "use net amounts", change: true });
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/send-back"))).toBe(false);
    // One button sends all queued changes; progress shows in the corner while the rebuild runs.
    fetchMock.mockImplementation(async (input) => {
      if (String(input).includes("/send-back")) {
        await new Promise<void>((r) => (release = r));
        return new Response(JSON.stringify(later("build")), { status: 200 });
      }
      return new Response(JSON.stringify(queued), { status: 200 });
    });
    // With changes in the queue, the note button adds words to them instead of being a second way back.
    expect(screen.getByRole("button", { name: "Add a note to these changes" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Send back to Build with a note/ })).toBeNull();
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    fireEvent.click(screen.getByRole("button", { name: /Send 1 queued change to Build/ }));
    expect(await screen.findByRole("status", { name: "Agent working" })).toBeTruthy();
    const back = fetchMock.mock.calls.find(([u]) => String(u).includes("/send-back"));
    expect(JSON.parse(String(back?.[1]?.body))).toEqual({ text: "" });
    release();
    await waitFor(() => expect(screen.queryByRole("status", { name: "Agent working" })).toBeNull());
    expect(scroll).toHaveBeenCalled();
  });

  /** A POST that stays open until the test lets it go, so the busy text can be read. */
  const holdPosts = (body: ChangeRequest) => {
    let release: () => void = () => {};
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "POST") await new Promise<void>((r) => (release = r));
      return new Response(JSON.stringify(body), { status: 200 });
    });
    const posts = () => fetchMock.mock.calls.filter(([, i]) => i?.method === "POST").map(([u]) => String(u));
    return { posts, release: () => release() };
  };

  const REPORT: ChangeReport = {
    model: "settled_totals", time: "2026-12-10T12:00:00Z", new: true, error: null, sql_diff: [], spec_diff: [], inputs: [],
    before: null, after: { rows: 20, columns: [] }, rows: null, tests: [],
  };
  const signPoint = {
    id: "F1", kind: "review_finding", stage: "build" as const, severity: "high" as const, text: "net_amount has the wrong sign.",
    resolution: "turn the sign", resolved_by: "engineer", resolved_time: "2026-12-10T12:03:00Z",
  };

  it("says what really runs: only an agent build says that the agent builds the model (D207)", async () => {
    const { posts, release } = holdPosts(later("build", { build: { ...later("build").build!, report: REPORT }, can_accept: true, accept_block: null }));
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    for (const [button, says, agent] of [
      [/^Refresh$/, /PRISM runs the tests on the saved model/, false],
      [/Mark build ready/, /PRISM runs the checks on the saved model/, false],
    ] as const) {
      fireEvent.click(await screen.findByRole("button", { name: button }));
      const status = await screen.findByRole("status", { name: "Agent working" });
      expect(status.textContent).toMatch(says);
      expect(/The agent builds the model/.test(status.textContent ?? "")).toBe(agent);
      release();
      await waitFor(() => expect(screen.queryByRole("status", { name: "Agent working" })).toBeNull());
    }
    fireEvent.click(screen.getByRole("button", { name: /Rebuild with a note/ }));
    fireEvent.change(screen.getByRole("textbox", { name: /Rebuild with a note/ }), { target: { value: "use net amounts" } });
    fireEvent.click(screen.getAllByRole("button", { name: /Rebuild|Send/ }).at(-1)!);
    expect((await screen.findByRole("status", { name: "Agent working" })).textContent).toContain("The agent builds the model");
    expect(posts().at(-1)).toContain("/send-back");
    release();
  });

  it("offers the saved model when it changed after the last check, and points to Mark build ready after it (D207)", async () => {
    let taken = false;
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": () => ({ status: 200, body: later("build", { saved_model: { changed: !taken, edited: true }, can_accept: taken, accept_block: null }) }),
      "POST /api/domains/fin/requests/REQ-1/use-model": () => {
        taken = true;
        return { status: 200, body: later("build", { saved_model: { changed: false, edited: true }, can_accept: true, accept_block: null }) };
      },
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Saved model not in this request")).textContent).toContain("No agent build runs");
    fireEvent.click(screen.getByRole("button", { name: "Use the saved model" }));
    expect((await screen.findByLabelText("Saved model is in this request")).textContent).toContain("Press Mark build ready");
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/send-back"))).toBe(false);
  });

  it("asks before an agent build that can change the saved model, and Keep my model starts nothing (D207)", async () => {
    const queued = later("build", {
      saved_model: { changed: false, edited: true }, queued_build: true,
      flags: [{ ...signPoint, change: "turn the sign" }],
    });
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": queued,
      "POST /api/domains/fin/requests/REQ-1/send-back": later("build"),
    });
    const sent = () => fetchMock.mock.calls.filter(([u]) => String(u).includes("/send-back")).length;
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const send = await screen.findByRole("button", { name: /Send 1 queued change to Build/ });
    fireEvent.click(send);
    const dialog = await screen.findByRole("dialog", { name: /Let the agent change your saved model/ });
    expect(dialog.textContent).toContain("PRISM keeps a copy");
    fireEvent.click(screen.getByRole("button", { name: "Keep my model" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(sent()).toBe(0);
    fireEvent.click(send);
    fireEvent.click(await screen.findByRole("button", { name: /Start the agent build/ }));
    await waitFor(() => expect(sent()).toBe(1));
  });

  it("asks before accepting a plan when a person's saved model waits, and says when the saved model does not build (D207)", async () => {
    const plan = later("plan", { files: { ...later("plan").files, plan: later("plan").files.build }, saved_model: { changed: false, edited: true }, can_accept: true, accept_block: null });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": plan });
    const view = wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Accept plan.md/ }));
    expect(await screen.findByRole("dialog", { name: /Let the agent change your saved model/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Keep my model" }));
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/accept"))).toBe(false);
    view.unmount();
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("build", {
        build: { ...later("build").build!, ok: false, error: "no column x", report: REPORT }, saved_model: { changed: false, edited: true }, can_accept: true, accept_block: null,
      }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Saved model does not build")).textContent).toContain("Fix it on the model page");
    expect(screen.queryByLabelText("Saved model is in this request")).toBeNull();
  });

  it("shows points PRISM closed as fixed, a kept model, and an AI answer that changed nothing (D207)", async () => {
    const build = { ...later("build").build!, report: REPORT, kept_earlier: true, ai_down: "This was not made. The SQL was not changed.", sql_kept: true };
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": later("build", {
        build,
        flags: [{ ...signPoint, resolution: "The saved SQL now turns the sign.", resolved_by: "agent", closed: true }],
      }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const flag = await screen.findByLabelText("Flag F1");
    expect(flag.textContent).toContain("fixed");
    expect(flag.textContent).toContain("PRISM closed this: The saved SQL now turns the sign.");
    expect(flag.textContent).not.toContain("agent decided");
    expect(screen.getByText(/so the SQL was not changed$/)).toBeTruthy();
    expect(screen.queryByText(/simple rules made this build/)).toBeNull();
    expect(screen.getByText(/press Bring it back/)).toBeTruthy();
  });

  it("gives each asked change its own row with number, problem, fix and result (D208)", async () => {
    const build = {
      ...later("build").build!,
      report: REPORT,
      changes: [
        { id: null, problem: null, change: "Use short names", done: "yes" as const, how: "Done." },
        { id: "F24", problem: "`time_zone` is lost.", change: "Keep each `time_zone`.", done: "no" as const, how: "No room for it." },
      ],
    };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("build", { build }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const row = await screen.findByLabelText("Change F24");
    expect(row.textContent).toBe("F24time_zone is lost.Fix asked for: Keep each time_zone.Answer: No room for it.Not made");
    expect(row.querySelectorAll("code")).toHaveLength(2);
    expect(within(screen.getByLabelText("Changes in this build")).getAllByRole("listitem")).toHaveLength(2);
  });

  it("says a shared answer once, and does not blame the connection when the AI did answer (D208)", async () => {
    const how = "This was not made.";
    const build = {
      ...later("build").build!,
      report: REPORT,
      ai_down: "The AI's answer for Build the model was longer than the 16,000 tokens allowed.",
      ai_answered: true,
      changes: ["F1", "F2"].map((id) => ({ id, problem: "p", change: "Do it.", done: "no" as const, how })),
    };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("build", { build }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    await screen.findByLabelText("Change F2");
    expect(screen.getAllByText(how)).toHaveLength(1);
    expect(screen.getByText("The AI gave no answer that PRISM could use, so simple rules made this build")).toBeTruthy();
    expect(screen.queryByText(/Fix the AI connection/)).toBeNull();
  });

  it("while the agent works, turns every request action off and shows progress under the actions", async () => {
    const review = later("review", { authors: ["engineer"], can_accept: true, accept_block: null });
    let release: () => void = () => {};
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": review });
    fetchMock.mockImplementation(async (input) => {
      if (String(input).includes("/accept")) await new Promise<void>((r) => (release = r));
      return new Response(JSON.stringify(review), { status: 200 });
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const approve = await screen.findByRole("button", { name: /Approve and publish/ });
    fireEvent.click(approve);
    const status = await screen.findByRole("status", { name: "Agent working" });
    const changes = screen.getByRole("button", { name: /Send back to Build with a note/ });
    expect(approve.matches(":disabled")).toBe(true);
    expect(changes.matches(":disabled")).toBe(true);
    const area = screen.getByRole("group", { name: "Request actions" });
    const buttons = [...area.querySelectorAll("button")];
    expect(buttons.length).toBeGreaterThan(3);
    expect(buttons.every((b) => b.matches(":disabled"))).toBe(true);
    // The panel sits after the actions, not over the Timeline.
    expect(changes.compareDocumentPosition(status) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(status.compareDocumentPosition(screen.getByRole("table", { name: "Timeline" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    release();
    await waitFor(() => expect(screen.queryByRole("status", { name: "Agent working" })).toBeNull());
    expect(changes.matches(":disabled")).toBe(false);
  });

  it("shows a refused action as a banner under the actions, with Dismiss", async () => {
    const review = later("review", { authors: ["engineer"], can_accept: true, accept_block: null });
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": review,
      "POST /api/domains/fin/requests/REQ-1/accept": () => ({ status: 409, body: { detail: "engineer wrote this request or one of its files, so another person approves it." } }),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const approve = await screen.findByRole("button", { name: /Approve and publish/ });
    fireEvent.click(approve);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("another person approves it");
    expect(alert.closest('[aria-label="Request error"]')).toBeTruthy();
    expect(approve.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss the error" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("in Review, a high finding needs a written override, and the approver sees every override", async () => {
    const high = { id: "F6", kind: "review_finding", stage: "review" as const, severity: "high" as const, text: "Card data is still in the output.", resolved_by: null, resolution: null, resolved_time: null };
    const open = later("review", { flags: [high], accept_block: "Clear the open flags first: F6." });
    const overridden = later("review", {
      flags: [{ ...high, resolved_by: "engineer", resolution: "Override: tokens only, checked with security", resolved_time: "x" }],
      overrides: [{ id: "F6", text: high.text, by: "engineer", reason: "tokens only, checked with security" }],
      can_accept: true, accept_block: null,
    });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": open, "POST /api/domains/fin/requests/REQ-1/flags/F6/resolve": overridden });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const flag = await screen.findByLabelText("Flag F6");
    expect(flag.textContent).toContain("write why it is safe");
    expect(screen.queryByRole("button", { name: /Keep as it is/ })).toBeNull();
    fireEvent.change(screen.getByLabelText("Decision for F6"), { target: { value: "tokens only, checked with security" } });
    fireEvent.click(screen.getByRole("button", { name: "Go ahead with this reason" }));
    expect((await screen.findByLabelText("Overrides")).textContent).toContain("Approving goes past 1 serious finding");
    const post = fetchMock.mock.calls.find(([u]) => String(u).includes("/flags/F6/resolve"));
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ text: "tokens only, checked with security" });
  });

  it("offers a new model when a change request describes another layer", async () => {
    const spec = later("spec", {
      model: "adyen_payment_base", layer: "base", target_hint: { layer: "mart", model_name: "daily_settled_totals" },
      flags: [{ id: "F1", kind: "target_mismatch", stage: "spec", severity: "high", text: "This request changes adyen_payment_base (base), but what it describes reads like a new mart model.", resolved_by: null, resolution: null, resolved_time: null }],
    });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": spec, "POST /api/domains/fin/requests/REQ-1/new-model": spec });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Build a new mart model instead/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/requests/REQ-1/new-model"))).toBe(true));
  });

  it("in Verify, a waiting line has a help balloon, a suggested check to try, automate or turn into a note", async () => {
    const v = later("verify");
    v.verify!.results[1] = { ...v.verify!.results[1], text: "Transactions without a card token still appear, with a blank token", hint: "Count the rows with a blank value (pan_token) in the input and in the output." };
    const query = "SELECT source_blank, output_blank FROM (SELECT 1 AS source_blank, 1 AS output_blank) WHERE output_blank < source_blank";
    const suggested = later("verify", {
      verify: v.verify,
      suggestions: {
        A2: {
          line: "A2", help: "Compare blank tokens in the input and the output.", query, why: "Rows come back only when a blank token is lost.",
          drafter: "rules", notice: null, result: { status: "passed", message: "no rows break it", failed_rows: 0, samples: [] },
          note: "Ran the suggested check on 20 output rows: no rows break it.", inputs: ["card_transaction"], time: "t1",
          new: "settled_totals__new", published: "settled_totals__published",
        },
      },
    });
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": v,
      "POST /api/domains/fin/requests/REQ-1/checks/A2/suggest": suggested,
      "POST /api/domains/fin/requests/REQ-1/check-query": { status: "failed", message: "1 rows break it", failed_rows: 1, samples: [{ n: 1 }] },
      "POST /api/domains/fin/requests/REQ-1/checks/A2/automate": suggested,
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "How to check A2" }));
    expect(screen.getByRole("note", { name: "Help for A2" }).textContent).toContain("blank value (pan_token)");
    fireEvent.click(screen.getByRole("button", { name: /Suggest a check/ }));
    const box = await screen.findByLabelText("Suggested check for A2");
    expect((screen.getByLabelText("Check query for A2") as HTMLTextAreaElement).value).toBe(query);
    expect(screen.getByLabelText("Query result for A2").textContent).toContain("holds");
    // It says, by name, which tables a query reads, and that it all runs here in PRISM
    expect(box.textContent).toContain("settled_totals__new (this build), settled_totals__published (the version live now)");
    expect(box.textContent).toContain("you do not need AWS");
    expect(screen.getByRole("note", { name: "Help for A2" }).textContent).toContain("Compare blank tokens");
    fireEvent.click(screen.getByRole("button", { name: "Use this note" }));
    expect((screen.getByLabelText("Note for A2") as HTMLInputElement).value).toBe("Ran the suggested check on 20 output rows: no rows break it.");
    fireEvent.change(screen.getByLabelText("Check query for A2"), { target: { value: "SELECT * FROM output WHERE x" } });
    expect(screen.queryByRole("button", { name: "Use this note" })).toBeNull(); // the note was for the suggested query
    fireEvent.click(screen.getByRole("button", { name: "Try it" }));
    expect((await screen.findByLabelText("Query result for A2")).textContent).toContain("breaks");
    fireEvent.click(screen.getByRole("button", { name: /Make it automatic/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/checks/A2/automate"))).toBe(true));
    const post = fetchMock.mock.calls.find(([u]) => String(u).includes("/checks/A2/automate"));
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ sql: "SELECT * FROM output WHERE x" });
    expect(box).toBeTruthy();
  });

  it("in Verify, a line turned into a query can go back to a person", async () => {
    const v = later("verify");
    v.verify!.results[1] = { ...v.verify!.results[1], how: "sql", check: "SELECT 1 WHERE false", status: "passed", message: "check query added by engineer: no rows break it", automated_by: "engineer" };
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": v, "POST /api/domains/fin/requests/REQ-1/checks/A2/manual": later("verify") });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Check A2")).textContent).toContain("query");
    fireEvent.click(screen.getByRole("button", { name: /Back to a person/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/checks/A2/manual"))).toBe(true));
  });

  it("in Verify, a line the built model fails cannot be marked as holding", async () => {
    const v = later("verify");
    v.verify!.results[0] = { ...v.verify!.results[0], status: "failed", message: "3 duplicate keys" };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": v });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const a1 = await screen.findByLabelText("Check A1");
    expect(a1.textContent).toContain("This line failed");
    expect(a1.textContent).not.toContain("It holds");
    expect(screen.getByLabelText("Next step").textContent).toContain("Fix A1. Press Fix with agent on that line.");
    expect(screen.getByLabelText("Check A2").textContent).toContain("It holds");
  });

  it("in Verify, the steward waits for the engineer and sees no next step to do", async () => {
    const v = later("verify", {
      viewer_waits: true, can_accept: false, waiting_for: "Data engineer",
      accept_block: "The build is with Data engineer, the engineer. Only Data engineer builds, verifies, fixes and answers its flags.",
      assign: { source: "prism", current: { stage: "verify", title: "Verify", choices: PEOPLE, user: "Data engineer", by: "Data steward", time: "2026-12-13T04:00:00Z" }, next: null, error: null, roles: {} },
    } as Partial<ChangeRequest>);
    v.verify!.results[0] = { ...v.verify!.results[0], status: "failed", message: "3 duplicate keys" };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": v });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByLabelText("Waiting for another person")).textContent).toContain("Waiting for Data engineer");
    expect(screen.getByLabelText("Who this stage is with").textContent).toContain("With Data engineer, who will build, verify and fix it.");
    expect(screen.queryByLabelText("Next step")).toBeNull();
    expect(screen.queryByRole("button", { name: /Ask to change the spec/ })).toBeNull();
  });

  it("an old request with no engineer asks for one before anyone builds", async () => {
    const b = later("build", {
      needs_engineer: true, viewer_waits: true, can_accept: false, waiting_for: null, can_reassign: true,
      accept_block: "No engineer is named to build this request. Press Name a person and pick the engineer first.",
      assign: { source: "prism", current: { stage: "build", title: "Build", choices: PEOPLE }, next: null, error: null, roles: {} },
    } as Partial<ChangeRequest>);
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": b });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const bar = await screen.findByLabelText("Who this stage is with");
    expect(bar.textContent).toContain("No engineer is named yet. Name the engineer first");
    expect(bar.textContent).not.toContain("Anyone allowed");
    expect(screen.getByRole("button", { name: /Name a person/ })).toBeTruthy();
    expect(screen.queryByLabelText("Next step")).toBeNull();
  });

  it("in Build, the engineer can ask to change the spec with a note", async () => {
    const b = later("build");
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": b, "POST /api/domains/fin/requests/REQ-1/spec-change": later("spec") });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Ask to change the spec/ }));
    expect(screen.getByText(/goes back to Spec, to the person who accepted it/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Ask to change the spec"), { target: { value: "Expect 52 rows, not 50" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Ask to change the spec" }).at(-1)!);
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/requests/REQ-1/spec-change"));
      expect(call && JSON.parse(String((call[1] as RequestInit).body))).toEqual({ text: "Expect 52 rows, not 50" });
    });
  });

  it("in Verify, checks on sample rows ask for data first, not a fix", async () => {
    const v = later("verify");
    v.verify!.sample_inputs = ["adyen_payments_accounting"];
    v.verify!.results[0] = { ...v.verify!.results[0], how: "sql", status: "not_observed", on_sample: true, sample_result: "failed", message: "Not checked on real data yet. On the sample rows: 1 rows break it" };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": v });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const next = (await screen.findByLabelText("Next step")).textContent ?? "";
    expect(next).toContain("Load data for adyen_payments_accounting first.");
    expect(next).toContain("press Run again here");
    expect(next).not.toContain("Fix with agent");
    expect(screen.getByText(/sample rows of/)).toBeTruthy();
  });

  it("in Verify, Fix with agent shows what it will do and changes nothing until Do it", async () => {
    const v = later("verify");
    v.verify!.results[0] = { ...v.verify!.results[0], how: "test", check: "no_card_numbers", status: "failed", message: "risk_profile_reference has 11 values that look like card numbers", card_hits: { risk_profile_reference: 11 } };
    const planned = later("verify", {
      fixes: {
        A1: {
          line: "A1",
          problem: "These columns have values that look like card numbers (13 to 19 digits that pass the card check digit):",
          findings: ["network_transaction_reference: 3 values", "risk_profile_reference: 11 values"],
          time: "t",
          options: [
            { id: "not_card_columns", title: "These are reference numbers, not card numbers", kind: "check", recommended: true, also_fixes: ["A5"], warning: "Pick this only if these columns can never hold a real card number.", steps: ["Tell the card number check that risk_profile_reference holds reference numbers.", "Verify runs again. Nothing in the model changes."] },
            {
              id: "rebuild", title: "Hide these values in the model", kind: "model", recommended: false, also_fixes: [], steps: ["The agent changes the model so risk_profile_reference shows only the last 4 digits."],
              confidence: { level: "medium", reasons: ["PRISM found the exact columns."], needs_review: false },
              checks: [
                { id: "key", label: "Key columns", text: "The change must not touch the key columns (transaction_id)." },
                { id: "sensitive", label: "Personal or card columns", text: "Personal and card columns must stay masked." },
              ],
            },
            { id: "own", title: "Tell the agent in your own words", kind: "model", recommended: false, also_fixes: [], steps: ["You write what is wrong."] },
          ],
        },
      },
    });
    planned.verify = v.verify;
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": v,
      "POST /api/domains/fin/requests/REQ-1/checks/A1/fix-plan": planned,
      "POST /api/domains/fin/requests/REQ-1/checks/A1/fix": later("verify"),
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Fix with agent/ }));
    const dialog = await screen.findByRole("dialog", { name: "Fix A1 with the agent" });
    expect(dialog.textContent).toContain("What is wrong");
    expect(dialog.textContent).toContain("Suggested");
    expect(dialog.textContent).toContain("This also fixes A5");
    expect(dialog.textContent).toContain("Nothing in the model changes.");
    expect(screen.getByRole("list", { name: "What Verify found" }).querySelectorAll("li").length).toBe(2);
    expect((screen.getByRole("radio", { name: "These are reference numbers, not card numbers" }) as HTMLInputElement).checked).toBe(true);
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/checks/A1/fix"))).toBe(false);
    fireEvent.click(screen.getByRole("radio", { name: "Tell the agent in your own words" }));
    expect((screen.getByRole("button", { name: /Add to queue/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Your words for A1"), { target: { value: "Mask it" } });
    fireEvent.click(screen.getByRole("radio", { name: "Hide these values in the model" }));
    expect(dialog.textContent).toContain("First tick each item under Check these things");
    expect(dialog.textContent).toContain("Medium confidence");
    expect(dialog.textContent).toContain("PRISM found the exact columns.");
    // the option's check list: nothing goes until every item is ticked (D153)
    const add = screen.getByRole("button", { name: /Add to queue/ }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "Key columns" }));
    expect(add.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "Personal or card columns" }));
    expect(add.disabled).toBe(false);
    expect(dialog.textContent).toContain("This waits in the queue");
    fireEvent.click(add);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/checks/A1/fix"))).toBe(true));
    const post = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/checks/A1/fix"));
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ option: "rebuild", text: null, checked: ["key", "sensitive"] });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Fix A1 with the agent" })).toBeNull());
  });

  it("in Verify, says when the AI is not working and keeps model fixes off", async () => {
    const v = later("verify");
    v.verify!.results[0] = { ...v.verify!.results[0], status: "failed", message: "the output has no column card_token", missing_columns: ["card_token"] };
    v.fixes = {
      A1: {
        line: "A1", problem: "The worked example for A1 expects columns that the model output does not have:", findings: ["card_token is missing"], time: "t",
        ai_down: "The AI service did not accept the key. Check the API key in Settings > LLM connection.",
        options: [
          { id: "drop_example_columns", title: "Take card_token out of the worked example", kind: "check", recommended: true, also_fixes: [], steps: ["Verify runs again."], warning: "Pick this only if A1 does not need card_token." },
          { id: "rebuild", title: "Add card_token to the model", kind: "model", recommended: false, also_fixes: [], steps: ["The agent adds card_token."], blocked: "The AI is not working, so the agent cannot change the model now." },
        ],
      },
    };
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": v });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Fix with agent/ }));
    const dialog = await screen.findByRole("dialog", { name: "Fix A1 with the agent" });
    expect(dialog.textContent).toContain("The AI is not working right now");
    expect((screen.getByRole("radio", { name: "Add card_token to the model" }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("radio", { name: "Take card_token out of the worked example" }) as HTMLInputElement).checked).toBe(true);
  });

  it("in Verify, a queued fix shows on its line with Undo, and one button sends every queued change", async () => {
    const v = later("verify", { queued_fixes: { A1: { title: "Add card_token to the model", note: "Add column card_token", by: "steward", time: "t" } } });
    v.verify!.results[0] = { ...v.verify!.results[0], status: "failed", message: "no card_token" };
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": v, "POST /api/domains/fin/requests/REQ-1/checks/A1/fix/undo": later("verify") });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const queued = await screen.findByLabelText("Queued fix for A1");
    expect(queued.textContent).toContain("Add card_token to the model");
    expect(screen.getByRole("button", { name: /Send 1 queued change to Build/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Undo/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/checks/A1/fix/undo"))).toBe(true));
  });

  it("when live, opens the model it published", async () => {
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("live", { live: { model: "settled_totals", by: "steward", time: "x", version: 2, pull_request: null, overrides: ["F6"] } }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByRole("link", { name: "Open settled_totals" })).getAttribute("href")).toContain("#/models/fin/settled_totals");
    expect(screen.getByText(/Approved past 1 serious finding \(F6\)/)).toBeTruthy();
  });

  it("in Verify, passing lines fold away and the conversation panel folds to the right, remembered", async () => {
    window.localStorage.removeItem("prism.request.sidePanel");
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("verify") });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect((await screen.findByText(/line passes|lines pass/)).closest("details")?.open).toBe(false);
    // From Verify on the panel starts folded; opening it is remembered
    fireEvent.click(screen.getByRole("button", { name: "Show the conversation panel" }));
    expect(window.localStorage.getItem("prism.request.sidePanel")).toBe("open");
    fireEvent.click(await screen.findByRole("button", { name: "Hide the conversation panel" }));
    expect(window.localStorage.getItem("prism.request.sidePanel")).toBe("closed");
    expect(screen.getByRole("button", { name: "Show the conversation panel" })).toBeTruthy();
    window.localStorage.removeItem("prism.request.sidePanel");
  });

  it("shows the Timeline as a table of 20 rows, newest first, with Show more", async () => {
    const timeline = Array.from({ length: 45 }, (_, n) => ({
      time: `2026-12-10T10:${String(n).padStart(2, "0")}:00Z`, actor: "engineer", actor_kind: "person" as const, event: "flag_resolved", detail: `event ${n}`,
    }));
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": req({ timeline }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const table = await screen.findByRole("table", { name: "Timeline" });
    const rows = () => table.querySelectorAll("tbody tr");
    expect(rows().length).toBe(20);
    expect(rows()[0].textContent).toContain("event 44");
    expect(screen.getByText(/Showing 20 of 45/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show 20 more" }));
    expect(rows().length).toBe(40);
    fireEvent.click(screen.getByRole("button", { name: "Show 5 more" }));
    expect(rows().length).toBe(45);
    fireEvent.click(screen.getByRole("button", { name: "Show fewer" }));
    expect(rows().length).toBe(20);
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(rows().length).toBe(45);
  });

  it("in Review, names who cannot approve; when live, opens the domain repo pull request", async () => {
    mockFetch({ "GET /api/domains/fin/requests/REQ-1": later("review", { authors: ["engineer"], can_accept: true, accept_block: null }) });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByRole("button", { name: /Approve and publish/ })).toBeTruthy();
    expect(screen.getByText(/Approval is by someone other than engineer/)).toBeTruthy();
    cleanup();
    const live = later("live", { live: { model: "settled_totals", by: "steward", time: "x", version: 1, pull_request: null } });
    const fetchMock = mockFetch({ "GET /api/domains/fin/requests/REQ-1": live, "POST /api/domains/fin/requests/REQ-1/pull-request": live });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    expect(await screen.findByText(/Live in PRISM: settled_totals v1 published by steward/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Open domain repo pull request/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/pull-request"))).toBe(true));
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

describe("checking a table or column named in a request (D160)", () => {
  const inputs = {
    objects: [
      { ref: "adyen_received_payments", kind: "object", system: "adyen", connector: "file_csv", key: ["psp_reference"], data: "datalake",
        columns: [{ name: "psp_reference", type: "string" }, { name: "payment_amount", type: "decimal(18,2)" }] },
    ],
    models: [],
  };
  const flag = { id: "F6", kind: "agent_concern", stage: "spec" as const, severity: "medium" as const,
    text: "This spec takes `received_amount` from `payment_amount`, because the catalog has no `amount` column in `adyen_received_payments`.",
    resolved_by: null, resolution: null, resolved_time: null };

  it("makes catalog names in a flag clickable and shows the columns, where rows are and masked sample rows", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/requests/REQ-1": req({ stage: "spec", inputs: ["adyen_received_payments"], flags: [flag],
        current: { intent: "# Intent: x", spec: "# Spec: x\n\nReads `adyen_received_payments` and `payment_amount`." },
        files: { intent: [], spec: [{ version: 1, author: "agent", actor_kind: "agent", time: "x", note: "", drafter: "ai" }] } }),
      "GET /api/domains/fin/model-inputs": inputs,
      "GET /api/domains/fin/catalog-card/adyen_received_payments?column=amount": {
        ref: "adyen_received_payments", found: true, kind: "object", system: "adyen", connector: "file_csv", key: ["psp_reference"],
        data: "datalake", columns: inputs.objects[0].columns, column: { name: "amount", found: false, closest: ["payment_amount"] },
        loads: [{ engine: "spark", status: "succeeded", time: "2026-12-18T02:51:09+00:00", file: "received.csv", rows: {} }],
        sample: { engine: "spark", layer: "datalake", columns: ["psp_reference", "shopper_email"], total: 40,
          rows: [{ psp_reference: "PSP1", shopper_email: "x•••@•••.com" }], masked: ["shopper_email"] },
      },
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    const flagBox = await screen.findByLabelText("Flag F6");
    await waitFor(() => expect(flagBox.querySelector('button[aria-label="Check adyen_received_payments"]')).toBeTruthy());
    // `received_amount` is a new output column, not in the catalog: it stays plain text.
    expect(flagBox.querySelector('button[aria-label="Check received_amount"]')).toBeNull();
    expect(screen.getAllByRole("button", { name: "Check payment_amount" }).length).toBe(2); // the flag and spec.md
    fireEvent.click(flagBox.querySelector('button[aria-label="Check amount"]')!);
    const panel = await screen.findByRole("dialog", { name: "Check adyen_received_payments" });
    expect((await screen.findByLabelText("Column check")).textContent).toContain("has no column amount");
    expect(screen.getByLabelText("Column check").textContent).toContain("payment_amount");
    expect(panel.textContent).toContain("Spark engine");
    expect(panel.textContent).toContain("Masked: shopper_email.");
    expect(screen.getByRole("link", { name: /Open in query/ }).getAttribute("href")).toBe("#/query/fin?object=adyen_received_payments&layer=datalake");
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("catalog-card/adyen_received_payments?column=amount"))).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Check adyen_received_payments" })).toBeNull();
  });

  it("says when a name is not in the catalog and offers the closest names", async () => {
    mockFetch({
      "GET /api/domains/fin/requests/REQ-1": req({ stage: "spec", flags: [{ ...flag, text: "Uses `adyen_received_payments`." }] }),
      "GET /api/domains/fin/model-inputs": inputs,
      "GET /api/domains/fin/catalog-card/adyen_received_payments": { ref: "adyen_received_payments", found: false, closest: ["adyen_received_payments_report"] },
    });
    wrap(<RequestPage domain="fin" id="REQ-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Check adyen_received_payments" }));
    expect(await screen.findByText(/is not in this domain's catalog/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "adyen_received_payments_report" })).toBeTruthy();
  });
});
