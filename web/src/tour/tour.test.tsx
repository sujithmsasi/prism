// @vitest-environment jsdom
// The guided tour (D200): it starts from #/tour, walks real pages, never writes, and is easy to leave and start again.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelListItem, SidebarData } from "@/api";
import type { RequestListItem } from "@/requestsApi";
import { App } from "@/App";
import { href, parseRoute } from "@/router";
import { cardPlace, fitLight, stopForHash } from "./Tour";
import { pickExamples, tourStops, type TourPicks } from "./steps";

const SIDE = {
  domain: "fin",
  systems: [{ name: "adyen", methods: [], object_count: 2, health: "healthy", objects: [{ name: "refunds", health: "never_run" }, { name: "payouts", health: "healthy" }] }],
  models: { base: 1, master: 1, mart: 0, total: 2 },
  requests_open: 1,
} as unknown as SidebarData;
const model = (name: string, status = "published") => ({ model: name, layer: "base", status, inputs: [], mode: "sql", key: [], last_run: null }) as unknown as ModelListItem;
const req = (id: string, stage: string, more: object = {}) => ({ id, stage, created: "2026-12-01", updated: null, open_questions: 0, open_flags: 0, ...more }) as unknown as RequestListItem;
const ALL: TourPicks = { domain: "fin", object: "payouts", loaded: true, model: "settled", request: "REQ-2" };

describe("what the tour shows", () => {
  it("picks a loaded table, the request that went furthest, and the model it made", () => {
    const picks = pickExamples("fin", SIDE, [model("first"), model("settled")], [
      req("REQ-1", "build"),
      req("REQ-2", "live", { live: { model: "settled", version: 1, by: "x", time: "t" } }),
      req("REQ-3", "live", { archived: true, updated: "2026-12-09" }),
    ]);
    expect(picks).toEqual(ALL);
  });

  it("skips drafts, and says so when a table has no load or the domain has no request", () => {
    const side = { ...SIDE, systems: [{ ...SIDE.systems[0], objects: [{ name: "refunds", health: "never_run" }] }] } as SidebarData;
    const picks = pickExamples("fin", side, [model("draft_one", "draft")], []);
    expect(picks).toEqual({ domain: "fin", object: "refunds", loaded: false, model: null, request: null });
    const stops = tourStops(picks);
    expect(stops.map((s) => s.id)).not.toContain("model");
    expect(stops.find((s) => s.id === "pipeline")!.text).toContain("no good load yet");
    const stages = stops.find((s) => s.id === "stages")!;
    expect(stages.to).toBe(href.requests("fin"));
    expect(stages.list).toHaveLength(8);
  });

  it("follows the work from data in to every AI call, each stop on a page PRISM has", () => {
    const stops = tourStops(ALL);
    expect(stops.map((s) => s.id)).toEqual(["welcome", "sources", "pipeline", "spec", "ask", "stages", "model", "publish", "lineage", "glossary", "ai-use", "end"]);
    for (const s of stops) expect(parseRoute(s.to).page, s.id).not.toBe("home");
  });

  it("still has a start and an end when there is no domain", () => {
    const stops = tourStops({ domain: null, object: null, loaded: false, model: null, request: null });
    expect(stops.map((s) => s.id)).toEqual(["welcome", "ai-use", "end"]);
  });
});

describe("where the card goes", () => {
  const card = { width: 384, height: 200 };
  const view = { width: 1440, height: 900 };
  it("goes below, else above, else beside the lit part, always inside the window", () => {
    expect(cardPlace({ left: 300, top: 100, width: 600, height: 200 }, card, view).top).toBe(312);
    expect(cardPlace({ left: 300, top: 600, width: 600, height: 280 }, card, view).top).toBe(388);
    expect(cardPlace({ left: 300, top: 60, width: 500, height: 820 }, card, view).left).toBe(812);
    expect(cardPlace({ left: 270, top: 60, width: 1160, height: 836 }, card, view)).toEqual({ left: 1044, top: 688 });
    expect(cardPlace({ left: 1300, top: 10, width: 130, height: 40 }, card, view).left).toBe(1044);
  });
  it("cuts a tall part short, so the card never covers it", () => {
    const light = fitLight({ left: 270, top: 70, width: 1160, height: 826 }, card, view)!;
    expect(light.height).toBe(606);
    expect(cardPlace(light, card, view).top).toBe(688);
    const small = { left: 300, top: 100, width: 600, height: 200 };
    expect(fitLight(small, card, view)).toBe(small);
  });
  it("keeps to the bottom on a phone, and moves up when the lit part is there", () => {
    const phone = { width: 390, height: 664 };
    expect(cardPlace({ left: 4, top: 60, width: 380, height: 200 }, { width: 366, height: 200 }, phone).top).toBe(452);
    expect(cardPlace({ left: 4, top: 400, width: 380, height: 200 }, { width: 366, height: 200 }, phone).top).toBe(12);
  });
});

it("finds the nearest stop for the browser's Back button, and none for another page", () => {
  const stops = tourStops(ALL);
  expect(stopForHash(stops, 4, href.object("fin", "payouts"))).toBe(3);
  expect(stopForHash(stops, 0, href.lineage("fin"))).toBe(8);
  expect(stopForHash(stops, 4, href.settings())).toBeNull();
  expect(stopForHash(stops, 10, href.domain("fin"), 11)).toBe(11);
  expect(stopForHash(stops, 10, href.requests("fin"), 11)).toBe(4);
});

describe("the tour in the app", () => {
  let calls: string[] = [];
  beforeEach(() => {
    calls = [];
    Element.prototype.scrollTo = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    const answers: Record<string, unknown> = {
      "/api/domains": [{ domain: "hr", description: "", owner: "o", object_count: 0 }, { domain: "fin", description: "", owner: "o", object_count: 2 }],
      "/api/domains/fin/sidebar": SIDE,
      "/api/domains/fin/models": [model("settled")],
      "/api/domains/fin/requests": [],
      "/api/domains/hr/sidebar": { ...SIDE, domain: "hr", systems: [] },
      "/api/domains/hr/models": [],
      "/api/domains/hr/requests": [],
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push(`${init?.method ?? "GET"} ${url}`);
      return url in answers ? new Response(JSON.stringify(answers[url]), { status: 200 }) : new Response("{}", { status: 404 });
    });
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.location.hash = "";
  });

  const open = async (hash: string) => {
    window.location.hash = hash;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><App /></QueryClientProvider>);
    await screen.findByRole("link", { name: "Take a tour of PRISM" });
  };
  const card = () => screen.findByRole("dialog", { name: "Guided tour" });
  const press = async (name: string) => fireEvent.click(within(await card()).getByRole("button", { name }));

  it("starts from the link, on the domain that is open", async () => {
    await open(href.requests("fin"));
    const link = screen.getByRole("link", { name: "Take a tour of PRISM" });
    expect(link.getAttribute("href")).toBe("#/tour");
    act(() => { window.location.hash = "#/tour"; });
    expect(within(await card()).getByRole("heading").textContent).toBe("Welcome to PRISM");
    await waitFor(() => expect(window.location.hash).toBe(href.domain("fin")));
  });

  it("opens each page in turn, goes back, and finishes, with no call that saves", async () => {
    await open(href.requests("fin"));
    act(() => { window.location.hash = "#/tour"; });
    const stops = tourStops({ domain: "fin", object: "payouts", loaded: true, model: "settled", request: null });
    await press("Start the tour");
    for (let i = 1; i < stops.length; i++) {
      await waitFor(() => expect(window.location.hash).toBe(stops[i].to));
      expect(within(await card()).getByRole("heading").textContent).toBe(stops[i].title);
      expect((await card()).textContent).toContain(`${i + 1} of ${stops.length}`);
      if (i === 2) {
        await press("Back");
        await waitFor(() => expect(window.location.hash).toBe(stops[1].to));
        await press("Next");
      }
      if (i < stops.length - 1) await press("Next");
    }
    await press("Finish");
    expect(screen.queryByRole("dialog", { name: "Guided tour" })).toBeNull();
    expect(calls.filter((c) => !c.startsWith("GET "))).toEqual([]);
  });

  it("follows the browser's Back and Forward to the stop each page showed", async () => {
    await open(href.requests("fin"));
    act(() => { window.location.hash = "#/tour"; });
    const last = tourStops({ domain: "fin", object: "payouts", loaded: true, model: "settled", request: null }).length;
    await press("Start the tour");
    for (let i = 2; i < last; i++) await press("Next");
    const at = async (n: number) => waitFor(async () => expect((await card()).textContent).toContain(`${n} of ${last}`));
    await at(last);
    act(() => window.history.back());
    await at(last - 1);
    act(() => window.history.forward());
    await at(last); // the first stops are on this page too
  });

  it("ends with Escape or when another page opens, and starts again from the link", async () => {
    await open("#/tour");
    await card();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Guided tour" })).toBeNull();
    act(() => { window.location.hash = "#/tour"; });
    await card();
    await waitFor(() => expect(window.location.hash).not.toBe("#/tour"));
    act(() => { window.location.hash = href.activity(); });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Guided tour" })).toBeNull());
  });

  it("moves with the arrow keys and keeps the page's shortcuts off", async () => {
    await open("#/tour");
    await card();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(within(await card()).getByRole("heading").textContent).toBe("Where the data comes from");
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(within(await card()).getByRole("heading").textContent).toBe("Welcome to PRISM");
    fireEvent.keyDown(window, { key: "ArrowRight", altKey: true }); // the browser's own shortcut
    expect(within(await card()).getByRole("heading").textContent).toBe("Welcome to PRISM");
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
  });
});
