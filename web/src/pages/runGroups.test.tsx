// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { GroupRun, RunGroupCandidate, RunGroupDetail } from "../api";
import { href, parseRoute } from "../router";
import { RunGroupEditor, emptyGroup, toBody } from "./RunGroupEditor";
import { RunGroupPage } from "./RunGroupPage";
import { RunGroupsPage } from "./RunGroupsPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.location.hash = "";
});

function mockFetch(routes: [string, unknown][]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    const hit = routes.find(([k]) => key.includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

function wrap(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

const cand = (object: string, system: string, over: Partial<RunGroupCandidate> = {}): RunGroupCandidate => ({
  object, system, connector: system === "aps" ? "jdbc" : "file_csv", description: null, freshness_tier: "end_of_day",
  runnable_locally: true, datalake_rows: 20, size: { class: "small", basis: "estimated from 20 current rows", rows: 20 },
  last_run: { status: "succeeded", started: "2026-12-05T05:00:00Z", minutes: 0.5 }, eligible: true, reason: null, run_group: null,
  ...over,
});

const CANDIDATES = [
  cand("paninfo", "aps"),
  cand("onetimetransaction", "aps"),
  cand("eft_return", "bank_gateway", { eligible: false, reason: "Already in run group eft_daily", run_group: "eft_daily" }),
];

const PLAN = {
  order: ["paninfo", "onetimetransaction"], member_minutes: { paninfo: 0.5, onetimetransaction: 0.5 }, sequential_minutes: 1,
  parallel_minutes: 0.5, budget_minutes: 45, over_budget: false, unknown: [], warnings: ["onetimetransaction is intraday: running it with the group can make it late"],
  runs_saved_per_trigger: 1,
};

const RUN: GroupRun = {
  group_run_id: "grp_20261205T050000_ab12", group: "aps_daily", spec_version: 1, spec_status: "published", engine: "local",
  etl_business_date: "2026-12-05", run_type: "manual", failure_policy: "continue", max_parallel: 4,
  started: "2026-12-05T05:00:00Z", finished: "2026-12-05T05:01:00Z", started_by: "local user", status: "partial",
  job_result: "failed", counts: { total: 2, ok: 1, failed: 1 },
  members: [
    { object: "paninfo", position: 1, status: "failed", message: "SourceError: the connection for aps is not set", batch_ids: [], rows: {}, files: 0, started: null, finished: null, minutes: 0.1, input: "extract" },
    { object: "onetimetransaction", position: 2, status: "succeeded", message: "1 file(s) loaded", batch_ids: ["b1"], rows: { datalake: 20 }, files: 1, started: null, finished: null, minutes: 0.4, input: "extract" },
  ],
};

const DETAIL: RunGroupDetail = {
  name: "aps_daily", description: "Small APS tables", owner: "domain owner", status: "published", enabled: true, version: 1,
  trigger: "schedule", schedule: "cron(0 6 * * ? *)", wait_limit_minutes: null, max_parallel: 4, failure_policy: "continue",
  members: ["paninfo", "onetimetransaction"], last_run: null,
  spec: { ...emptyGroup(), name: "aps_daily", trigger: "schedule", schedule: "cron(0 6 * * ? *)", members: [{ object: "paninfo", after: [] }, { object: "onetimetransaction", after: [] }] },
  yaml: "name: aps_daily\n", has_published: true, baseline: false, live_version: 1, versions: [],
  member_details: [{ ...CANDIDATES[0], after: [] }, { ...CANDIDATES[1], after: [] }], problems: [], plan: PLAN, runs: [RUN],
};

describe("run group routes and helpers", () => {
  it("parses run group routes", () => {
    expect(parseRoute("#/run-groups/d")).toEqual({ page: "run-groups", domain: "d" });
    expect(parseRoute("#/run-groups/d/new?add=a,b")).toEqual({ page: "run-group-edit", domain: "d", group: "new", add: ["a", "b"] });
    expect(parseRoute("#/run-groups/d/g/edit")).toEqual({ page: "run-group-edit", domain: "d", group: "g", add: [] });
    expect(parseRoute("#/run-groups/d/g/runs?run=r1")).toEqual({ page: "run-group", domain: "d", group: "g", tab: "runs", run: "r1" });
    expect(href.editRunGroup("d", "g", ["x"])).toBe("#/run-groups/d/g/edit?add=x");
    expect(href.runGroup("d", "g", "runs", "r1")).toBe("#/run-groups/d/g/runs?run=r1");
  });

  it("leaves optional fields out of the body", () => {
    const body = toBody({ ...emptyGroup(), name: "g", schedule: "cron(0 6 * * ? *)", wait_limit_minutes: 5 });
    expect(body).not.toHaveProperty("schedule");
    expect(body).not.toHaveProperty("wait_limit_minutes");
    expect(body).not.toHaveProperty("description");
    expect(toBody({ ...emptyGroup(), trigger: "schedule", schedule: "0 6 * * *" }).schedule).toBe("0 6 * * *");
  });
});

describe("run group pages", () => {
  it("lists groups with trigger, members and last run", async () => {
    mockFetch([["GET /api/domains/d/run-groups", [{ ...DETAIL, last_run: RUN }]]]);
    wrap(<RunGroupsPage domain="d" />);
    expect(await screen.findByText("aps_daily")).toBeTruthy();
    expect(screen.getByText(/On a schedule: cron\(0 6/)).toBeTruthy();
    expect(screen.getByText("Partial")).toBeTruthy();
    expect(screen.getByText(/1 of 2 ok/)).toBeTruthy();
  });

  it("walks the editor: name and trigger, members, settings, review, save and publish", async () => {
    const preview = { valid: true, errors: [], problems: [], plan: PLAN, yaml: "name: aps_daily\nmembers:\n- paninfo\n" };
    const fetchMock = mockFetch([
      ["GET /api/domains/d/run-groups-candidates", CANDIDATES],
      ["POST /api/domains/d/run-groups-preview", preview],
      ["PUT /api/domains/d/run-groups/aps_daily", { ...DETAIL, status: "draft" }],
      ["POST /api/domains/d/run-groups/aps_daily/publish", DETAIL],
    ]);
    wrap(<RunGroupEditor domain="d" group="new" add={["paninfo"]} />);
    await screen.findByLabelText("Name");
    const cont = () => screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    expect(cont().disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "aps_daily" } });
    fireEvent.click(screen.getByRole("button", { name: /On a schedule/ }));
    expect(cont().disabled).toBe(true); // a schedule is needed
    fireEvent.click(screen.getByText("Daily 06:00 UTC"));
    fireEvent.click(cont());
    // Members: the one added from the source system is ticked; a grouped object cannot be ticked.
    expect((screen.getByLabelText("Include paninfo") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Include eft_return") as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText("Already in run group eft_daily")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Include onetimetransaction"));
    expect(screen.getByText("2 selected")).toBeTruthy();
    await waitFor(() => expect(cont().disabled).toBe(false));
    fireEvent.click(cont());
    // Order and settings: onetimetransaction waits on paninfo, failure policy skips dependants.
    fireEvent.change(screen.getByLabelText("onetimetransaction waits on"), { target: { value: "paninfo" } });
    fireEvent.click(screen.getByRole("button", { name: /Skip dependants/ }));
    await waitFor(() => expect(cont().disabled).toBe(false));
    fireEvent.click(cont());
    expect(await screen.findByText("Executions saved per trigger")).toBeTruthy();
    expect(screen.getByText(/is intraday/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Save and publish/ }));
    await waitFor(() => expect(window.location.hash).toBe("#/run-groups/d/aps_daily"));
    const put = fetchMock.mock.calls.find(([u, i]) => String(u).endsWith("/run-groups/aps_daily") && i?.method === "PUT");
    const body = JSON.parse(String(put?.[1]?.body)).spec;
    expect(body.trigger).toBe("schedule");
    expect(body.schedule).toBe("cron(0 6 * * ? *)");
    expect(body.failure_policy).toBe("stop_dependents");
    expect(body.members).toEqual([{ object: "paninfo", after: [] }, { object: "onetimetransaction", after: ["paninfo"] }]);
    expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/publish") && i?.method === "POST")).toBe(true);
  });

  it("shows a group run per member and offers Rerun failed members", async () => {
    mockFetch([
      ["GET /api/domains/d/run-groups/aps_daily/domain-repo/status", { configured: false, repo: null, history: [], latest: null, error: null }],
      ["GET /api/domains/d/run-groups/aps_daily/run-options", [
        { object: "paninfo", system: "aps", connector: "jdbc", runnable: true, options: [], default: "extract", reason: null },
        { object: "onetimetransaction", system: "aps", connector: "jdbc", runnable: true, options: [], default: "extract", reason: null },
      ]],
      ["GET /api/domains/d/run-groups/aps_daily", DETAIL],
      ["GET /api/engines", [{ value: "local", label: "Local (PyIceberg)", available: true, reason: "", default: true }]],
    ]);
    wrap(<RunGroupPage domain="d" group="aps_daily" tab="runs" run={null} />);
    expect(await screen.findByText("grp_20261205T050000_ab12")).toBeTruthy();
    expect(screen.getAllByText("Failed").length).toBeGreaterThan(0);
    expect(screen.getByText(/connection for aps is not set/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Rerun failed members \(1\)/ }));
    const dialog = await screen.findByRole("dialog", { name: "Rerun failed members" });
    await waitFor(() => expect(dialog.textContent).toContain("paninfo"));
    expect(dialog.textContent).not.toContain("onetimetransaction");
    expect((screen.getByLabelText("Reprocess files already loaded") as HTMLInputElement).checked).toBe(true);
  });
});
