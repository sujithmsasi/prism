// @vitest-environment jsdom
// The side menu grouped by the work people do (D157): source data with each system's objects, build tables, run
// and check, then pages for all domains; All domains and New domain in the domain picker; Recently opened in search.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { SidebarObject } from "./api";
import type { Route } from "./router";
import { href } from "./router";
import { AppShell, NAV_TIPS, visibleObjects } from "./components/layout/AppShell";
import { CommandPalette } from "./components/CommandPalette";
import { pushRecent } from "./lib/recent";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

beforeEach(() => {
  Element.prototype.scrollTo = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

function mockFetch(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    const hit = Object.entries(routes).filter(([k]) => key.endsWith(k)).sort((a, b) => b[0].length - a[0].length)[0];
    return hit ? new Response(JSON.stringify(hit[1]), { status: 200 }) : new Response("{}", { status: 404 });
  });
}

const APS: SidebarObject[] = Array.from({ length: 12 }, (_, i) => ({ name: `aps_table_${String(i + 1).padStart(2, "0")}`, health: "healthy" }));
const SIDEBAR = {
  domain: "fin",
  systems: [
    { name: "adyen", methods: [], object_count: 2, health: "healthy", objects: [{ name: "payouts", health: "healthy" }, { name: "settlement", health: "failed" }] },
    { name: "aps", methods: [], object_count: 12, health: "healthy", objects: APS },
  ],
  models: { base: 6, master: 4, mart: 4, total: 14 },
  requests_open: 2,
};

function shell(route: Route, activeSystem: string | null = null) {
  mockFetch({
    "GET /api/domains": [{ domain: "fin", description: "", owner: "o", object_count: 14 }, { domain: "hr", description: "", owner: "o", object_count: 3 }],
    "GET /api/domains/fin/sidebar": SIDEBAR,
  });
  return wrap(
    <AppShell route={route} crumbs={[{ label: "x" }]} activeSystem={activeSystem}>
      <p>body</p>
    </AppShell>,
  );
}

const groupLabels = (nav: HTMLElement) => [...nav.querySelectorAll("[data-nav-group]")].map((g) => g.getAttribute("data-nav-group"));

describe("side menu", () => {
  it("groups the menu by work, with pages for all domains last and no Recent group (A2)", async () => {
    pushRecent({ domain: "fin", object: "payouts" });
    shell({ page: "domain", domain: "fin" });
    const nav = await screen.findByRole("navigation", { name: "Catalog" });
    await within(nav).findByText("adyen");
    expect(groupLabels(nav)).toEqual(["Source data", "Build tables", "Run and check", "All domains"]);
    expect(nav.textContent).not.toMatch(/Recent/);
    const all = nav.querySelector('[data-nav-group="All domains"]') as HTMLElement;
    expect([...all.querySelectorAll("a")].map((a) => a.textContent)).toEqual(["Knowledge", "Activity log", "AI use", "App logs", "Settings"]);
    const run = nav.querySelector('[data-nav-group="Run and check"]') as HTMLElement;
    expect(run.textContent).toContain("Run groups");
    expect(run.textContent).toContain("Workflows");
    expect(run.textContent).toContain("Query data");
    expect(within(nav).getByRole("link", { name: "Add source data" }).getAttribute("href")).toBe(href.onboard("fin"));
    expect(within(nav).queryByText("New domain")).toBeNull();
    expect(within(nav).queryByText("All domains", { selector: "a *, a" })).toBeNull();
  });

  it("opens the system of the open object, marks the object and links to the rest (A3)", async () => {
    shell({ page: "object", domain: "fin", object: "aps_table_11", tab: "spec" }, "aps");
    const nav = await screen.findByRole("navigation", { name: "Catalog" });
    const list = await within(nav).findByRole("list", { name: "Objects in aps" });
    const links = within(list).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual([...APS.slice(0, 7).map((o) => o.name), "aps_table_11", "See all 12 objects"]);
    const current = within(list).getByRole("link", { name: "aps_table_11" });
    expect(current.getAttribute("aria-current")).toBe("page");
    expect(current.getAttribute("href")).toBe(href.object("fin", "aps_table_11"));
    expect(within(list).getByRole("link", { name: "See all 12 objects" }).getAttribute("href")).toBe(href.system("fin", "aps"));
    expect(within(nav).queryByRole("list", { name: "Objects in adyen" })).toBeNull();
  });

  it("shows and hides a system's objects with its button, and remembers it (A4)", async () => {
    shell({ page: "domain", domain: "fin" });
    const nav = await screen.findByRole("navigation", { name: "Catalog" });
    const toggle = await within(nav).findByRole("button", { name: "Show objects in adyen" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    const list = within(nav).getByRole("list", { name: "Objects in adyen" });
    expect(within(list).getAllByRole("link").map((a) => a.textContent)).toEqual(["payouts", "settlement"]);
    expect(within(nav).getByRole("button", { name: "Hide objects in adyen" }).getAttribute("aria-expanded")).toBe("true");
    expect(JSON.parse(window.localStorage.getItem("prism.nav.open-systems") ?? "[]")).toEqual(["fin/adyen"]);
    fireEvent.click(within(nav).getByRole("button", { name: "Hide objects in adyen" }));
    expect(within(nav).queryByRole("list", { name: "Objects in adyen" })).toBeNull();
  });

  it("hides the objects of the open page's system too when asked (A4)", async () => {
    shell({ page: "object", domain: "fin", object: "aps_table_11", tab: "spec" }, "aps");
    const nav = await screen.findByRole("navigation", { name: "Catalog" });
    await within(nav).findByRole("list", { name: "Objects in aps" });
    fireEvent.click(within(nav).getByRole("button", { name: "Hide objects in aps" }));
    expect(within(nav).queryByRole("list", { name: "Objects in aps" })).toBeNull();
    expect(within(nav).getByRole("button", { name: "Show objects in aps" }).getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(within(nav).getByRole("button", { name: "Show objects in aps" }));
    expect(within(nav).getByRole("list", { name: "Objects in aps" })).toBeTruthy();
  });

  it("always shows Base, Master, Mart and Import existing job under Models (A5)", async () => {
    shell({ page: "domain", domain: "fin" });
    const layers = await screen.findByLabelText("Model layers");
    const link = (h: string) => layers.querySelector(`a[href="${h}"]`)?.textContent;
    expect(await within(layers).findByText("6")).toBeTruthy();
    expect(link(href.models("fin", "base"))).toBe("Base6");
    expect(link(href.models("fin", "master"))).toBe("Master4");
    expect(link(href.models("fin", "mart"))).toBe("Mart4");
    expect(link(href.modelImport("fin"))).toBe("Import existing job");
  });

  it("puts All domains and New domain in the domain picker (A6)", async () => {
    shell({ page: "domain", domain: "fin" });
    const picker = await screen.findByRole("button", { name: "Switch domain" });
    await act(async () => {
      fireEvent.pointerDown(picker, { button: 0, ctrlKey: false });
      fireEvent.keyDown(picker, { key: "Enter" });
    });
    const menu = await screen.findByRole("menu");
    const items = within(menu).getAllByRole("menuitem").map((i) => i.textContent ?? "");
    expect(items.some((t) => t.startsWith("fin"))).toBe(true);
    expect(items).toContain("All domains");
    expect(items).toContain("New domain");
  });

  it("gives every menu link a tooltip (A8)", async () => {
    shell({ page: "object", domain: "fin", object: "aps_table_02", tab: "spec" }, "aps");
    const nav = await screen.findByRole("navigation", { name: "Catalog" });
    await within(nav).findByRole("list", { name: "Objects in aps" });
    const items = [...nav.querySelectorAll("a, [aria-disabled]")];
    expect(items.length).toBeGreaterThan(20);
    for (const el of items) expect(el.parentElement?.querySelector(":scope > .sr-only")?.textContent, el.textContent ?? "").toBeTruthy();
    expect(screen.getByText(NAV_TIPS.addSource, { selector: ".sr-only" })).toBeTruthy();
  });
});

describe("objects shown under an open system", () => {
  const objs = APS;
  it("shows all when there are 8 or fewer, else the first ones plus the open object", () => {
    expect(visibleObjects(objs.slice(0, 8), null).map((o) => o.name)).toEqual(objs.slice(0, 8).map((o) => o.name));
    expect(visibleObjects(objs, null).map((o) => o.name)).toEqual(objs.slice(0, 8).map((o) => o.name));
    expect(visibleObjects(objs, "aps_table_03").map((o) => o.name)).toEqual(objs.slice(0, 8).map((o) => o.name));
    expect(visibleObjects(objs, "aps_table_12").map((o) => o.name)).toEqual([...objs.slice(0, 7), objs[11]].map((o) => o.name));
  });
});

describe("search box", () => {
  it("lists recently opened objects of this domain, newest first, when nothing is typed (A7)", async () => {
    pushRecent({ domain: "fin", object: "payouts", system: "adyen" });
    pushRecent({ domain: "hr", object: "staff" });
    pushRecent({ domain: "fin", object: "aps_table_02", system: "aps" });
    mockFetch({});
    wrap(<CommandPalette open onClose={() => {}} domain="fin" />);
    const options = screen.getAllByRole("option").map((o) => o.textContent ?? "");
    expect(screen.getByText("Recently opened")).toBeTruthy();
    expect(options[0]).toContain("aps_table_02");
    expect(options[1]).toContain("payouts");
    expect(options.some((o) => o.includes("staff"))).toBe(false);
    fireEvent.change(screen.getByLabelText("Search the catalog"), { target: { value: "x" } });
    expect(screen.queryByText("Recently opened")).toBeNull();
  });
});
