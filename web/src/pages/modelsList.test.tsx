// @vitest-environment jsdom
// The Models list (D132): layer menu, tooltips, the "Describe what you need" box, selection, bulk delete and row actions.
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { ModelListItem } from "../api";
import { crumbsFor } from "../App";
import { AppShell, NAV_TIPS } from "../components/layout/AppShell";
import { Tooltip } from "../components/ui/tooltip";
import { href, parseRoute } from "../router";
import { copyName, ModelsPage } from "./ModelsPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
  window.location.hash = "";
});

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

function mockFetch(routes: Record<string, unknown | ((init?: RequestInit) => { status: number; body: unknown })>) {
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

const item = (model: string, layer: string, status: ModelListItem["status"] = "draft"): ModelListItem => ({
  model, layer, status, description: `${model} description`, inputs: ["paninfo"], mode: "sql", key: ["k"], last_run: null,
});
const LIST = [item("card_transaction", "base", "baseline"), item("merchant_activity", "master"), item("merchant_day", "mart"), item("fee_totals", "mart")];

describe("model routes", () => {
  it("carry a layer filter and a new model's layer and words for the agent", () => {
    expect(parseRoute("#/models/fin?layer=mart")).toEqual({ page: "models", domain: "fin", layer: "mart" });
    expect(href.models("fin", "master")).toBe("#/models/fin?layer=master");
    expect(href.models("fin")).toBe("#/models/fin");
    const link = href.model("fin", "new", { layer: "mart", prompt: "one row per merchant per day" });
    expect(parseRoute(link)).toEqual({ page: "model", domain: "fin", model: "new", layer: "mart", prompt: "one row per merchant per day" });
    expect(href.model("fin", "m1")).toBe("#/models/fin/m1");
    expect(crumbsFor(parseRoute("#/models/fin?layer=mart"), null).map((c) => c.label)).toEqual(["fin", "Models", "Mart"]);
  });

  it("names a copy without clashing", () => {
    expect(copyName("m", ["m"])).toBe("m_copy");
    expect(copyName("m", ["m", "m_copy", "m_copy_2"])).toBe("m_copy_3");
  });
});

describe("side bar", () => {
  it("has a tooltip on every item and Base, Master, Mart and Import under Models", async () => {
    mockFetch({
      "GET /api/domains": [{ domain: "fin", description: "", owner: "o", systems: 1, objects: 1 }],
      "GET /api/domains/fin/sidebar": { domain: "fin", systems: [{ name: "adyen", methods: ["file"], object_count: 3, health: "healthy" }], models: { base: 1, master: 1, mart: 2, total: 4 } },
      "GET /api/domains/fin/models": LIST,
    });
    Element.prototype.scrollTo = vi.fn();
    wrap(
      <AppShell route={{ page: "models", domain: "fin", layer: "mart" }} crumbs={[{ label: "Models" }]}>
        <p>body</p>
      </AppShell>,
    );
    const nav = await screen.findByRole("navigation", { name: "Catalog" });
    expect(nav.textContent).not.toContain("Models: base and master");
    const layers = await screen.findByLabelText("Model layers");
    const link = (h: string) => layers.querySelector(`a[href="${h}"]`)?.textContent;
    expect(link(href.models("fin", "base"))).toBe("Base1");
    expect(link(href.models("fin", "mart"))).toBe("Mart2");
    expect(link(href.modelImport("fin"))).toBe("Import existing job");
    expect(layers.querySelector(`a[href="${href.models("fin", "mart")}"]`)?.getAttribute("aria-current")).toBe("page");
    // Every link and disabled item in the side bar sits inside a tooltip wrapper with its own description.
    const items = [...nav.querySelectorAll("a, [aria-disabled]")];
    expect(items.length).toBeGreaterThan(10);
    for (const el of items) expect(el.parentElement?.querySelector(":scope > .sr-only")?.textContent, el.textContent ?? "").toBeTruthy();
    expect(screen.getByText(NAV_TIPS.mart, { selector: ".sr-only" })).toBeTruthy();
    expect(screen.getByText("adyen: 3 objects, their ingestion methods and last loads", { selector: ".sr-only" })).toBeTruthy();
  });

  it("shows a tooltip on keyboard focus at once and on hover after a delay", async () => {
    vi.useFakeTimers();
    render(<Tooltip content="What this page is for"><a href="#/x">Item</a></Tooltip>);
    fireEvent.focus(screen.getByText("Item"));
    act(() => vi.advanceTimersByTime(0));
    expect(screen.getByRole("tooltip").textContent).toBe("What this page is for");
    fireEvent.blur(screen.getByText("Item"));
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.mouseEnter(screen.getByText("Item").parentElement!);
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => vi.advanceTimersByTime(400));
    expect(screen.getByRole("tooltip")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
  });
});

describe("models list", () => {
  it("filters by layer, status and search", async () => {
    mockFetch({ "GET /api/domains/fin/models": LIST });
    wrap(<ModelsPage domain="fin" layer="mart" />);
    expect(await screen.findByText("Mart models")).toBeTruthy();
    expect(screen.getByText("merchant_day")).toBeTruthy();
    expect(screen.queryByText("card_transaction")).toBeNull();
    fireEvent.change(screen.getByLabelText("Search models"), { target: { value: "fee" } });
    expect(screen.queryByText("merchant_day")).toBeNull();
    expect(screen.getByText("fee_totals")).toBeTruthy();
  });

  it("Quick draft opens a new model with the words for the agent", async () => {
    mockFetch({ "GET /api/domains/fin/models": LIST });
    wrap(<ModelsPage domain="fin" layer="mart" />);
    const box = await screen.findByLabelText("Describe what you need");
    fireEvent.change(box, { target: { value: "daily totals per merchant" } });
    fireEvent.click(screen.getByRole("button", { name: /Quick draft/ }));
    expect(parseRoute(window.location.hash)).toEqual({ page: "model", domain: "fin", model: "new", layer: "mart", prompt: "daily totals per merchant" });
  });

  it("Enter starts a request on the layer and opens it (D134)", async () => {
    const fetchMock = mockFetch({ "GET /api/domains/fin/models": LIST, "POST /api/domains/fin/requests": { id: "REQ-4" } });
    wrap(<ModelsPage domain="fin" layer="mart" />);
    const box = await screen.findByLabelText("Describe what you need");
    fireEvent.change(box, { target: { value: "daily totals per merchant" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(window.location.hash).toBe("#/requests/fin/REQ-4"));
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ text: "daily totals per merchant", layer: "mart" });
  });

  it("selects rows, confirms and deletes them, and reports a refused delete", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/models": LIST,
      "DELETE /api/domains/fin/models/card_transaction": () => ({ status: 409, body: { detail: "card_transaction is still used by model merchant_activity; remove it there first" } }),
      "DELETE /api/domains/fin/models/merchant_day": { model: "merchant_day", deleted: true, hidden_in_workspace: false },
    });
    wrap(<ModelsPage domain="fin" />);
    fireEvent.click(await screen.findByLabelText("Select card_transaction"));
    fireEvent.click(screen.getByLabelText("Select merchant_day"));
    expect(screen.getByRole("toolbar", { name: "Selected models" }).textContent).toContain("2 selected");
    expect(window.location.hash).toBe(""); // ticking a box does not open the model
    fireEvent.click(screen.getByRole("button", { name: /^Delete$/ }));
    expect(screen.getByText("Delete 2 models?")).toBeTruthy();
    expect(screen.getByText(/hidden in this workspace only/)).toBeTruthy(); // card_transaction is In repo
    fireEvent.click(screen.getByRole("button", { name: "Delete 2 models" }));
    expect(await screen.findByText("Deleted 1 of 2; 1 refused")).toBeTruthy();
    expect(screen.getByText(/still used by model merchant_activity/)).toBeTruthy();
    const deletes = fetchMock.mock.calls.filter(([, i]) => i?.method === "DELETE").map(([u]) => String(u));
    expect(deletes).toEqual(["/api/domains/fin/models/card_transaction", "/api/domains/fin/models/merchant_day"]);
  });

  it("selects all shown rows with the header box", async () => {
    mockFetch({ "GET /api/domains/fin/models": LIST });
    wrap(<ModelsPage domain="fin" layer="mart" />);
    fireEvent.click(await screen.findByLabelText("Select all models"));
    expect(screen.getByRole("toolbar", { name: "Selected models" }).textContent).toContain("2 selected");
  });

  it("runs a model from its row menu", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/fin/models": LIST,
      "POST /api/domains/fin/models/merchant_day/run": { status: "passed", message: "Wrote 3 rows to mart.merchant_day" },
    });
    wrap(<ModelsPage domain="fin" />);
    fireEvent.keyDown(await screen.findByLabelText("Actions for merchant_day"), { key: "Enter" });
    fireEvent.click(await screen.findByText("Run now"));
    expect(await screen.findByText("merchant_day: Wrote 3 rows to mart.merchant_day")).toBeTruthy();
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => String(u).includes("/merchant_day/run") && i?.method === "POST")).toBe(true));
  });
});
