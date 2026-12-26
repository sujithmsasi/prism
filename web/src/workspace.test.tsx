// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { BRAND } from "./brand";
import { AuthGate } from "./components/AuthGate";
import { matchesDomain } from "./pages/DomainsPage";
import { NewDomainPage } from "./pages/NewDomainPage";
import { activityIcon } from "./pages/ActivityPage";
import { href, parseRoute } from "./router";
import { domainFormErrors, initials, methodOnlyName, toSnake, type DomainCard, type NewDomain } from "./workspace";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const AUTH_CONFIG = {
  enabled: true,
  enforce_api: false,
  users: [
    { username: "admin", name: "Platform admin", role: "admin", role_description: "Platform admin: everything" },
    { username: "viewer", name: "Read-only viewer", role: "viewer", role_description: "Viewer: read-only" },
  ],
  password_hint: "prism",
  sso: { available: false, label: "Single sign-on (SSO)", message: "Not configured in this environment" },
};

function wrap(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{children}</QueryClientProvider>);
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe("helpers", () => {
  it("makes initials and snake_case names", () => {
    expect(initials("Platform admin")).toBe("PA");
    expect(initials("viewer")).toBe("VI");
    expect(initials("  ")).toBe("?");
    expect(toSnake("Treasury & Cash Management")).toBe("treasury_cash_management");
    expect(toSnake("  2024 Ledger ")).toBe("d_2024_ledger");
  });

  it("checks the domain form", () => {
    const base: NewDomain = { domain: "treasury", owner: "Owner", tags: [], source_systems: [{ name: "bank", connector: "file_csv" }] };
    expect(domainFormErrors(base)).toEqual({});
    const bad = domainFormErrors({
      ...base,
      domain: "Treasury Ops",
      owner: " ",
      source_systems: [{ name: "bank", connector: "file_csv" }, { name: "bank", connector: "jdbc" }, { name: "Bad Name", connector: "cdc" }],
    });
    expect(Object.keys(bad).sort()).toEqual(["domain", "owner", "system.1", "system.2"]);
  });

  it("asks for the business system's name, not the ingestion method", () => {
    expect(methodOnlyName("jdbc_extract_system")).toBe(true);
    expect(methodOnlyName("cdc_feed")).toBe(true);
    expect(methodOnlyName("erp_core")).toBe(false);
    expect(methodOnlyName("bank_gateway")).toBe(false);
    const errs = domainFormErrors({ domain: "ops", owner: "o", tags: [], source_systems: [{ name: "csv_files", connector: "file_csv" }] });
    expect(errs["system.0"]).toMatch(/business system/);
  });

  it("parses the new routes", () => {
    expect(parseRoute("#/")).toEqual({ page: "home" });
    expect(parseRoute(href.newDomain())).toEqual({ page: "new-domain" });
    expect(parseRoute(href.activity("run"))).toEqual({ page: "activity", kind: "run" });
    expect(parseRoute(href.activity())).toEqual({ page: "activity", kind: null });
  });

  it("filters domain cards and picks activity icons", () => {
    const card = {
      domain: "treasury", owner: "Cash owner", description: "Bank balances", steward: null, tags: ["liquidity"],
      systems: [{ name: "bank_statements", methods: [{ connector: "file_csv" }], object_count: 0 }],
    } as unknown as DomainCard;
    expect(matchesDomain(card, "")).toBe(true);
    expect(matchesDomain(card, "LIQUID")).toBe(true);
    expect(matchesDomain(card, "bank_state")).toBe(true);
    expect(matchesDomain(card, "payroll")).toBe(false);
    expect(activityIcon("run")).not.toBe(activityIcon("sign_in"));
  });
});

describe("sign-in gate", () => {
  it("shows the sign-in page without a session, then the app after signing in", async () => {
    let signedIn = false;
    const calls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url.endsWith("/api/auth/config")) return json(AUTH_CONFIG);
      if (url.endsWith("/api/auth/me")) return signedIn ? json({ enabled: true, user: AUTH_CONFIG.users[0] }) : json({ detail: "Not signed in" }, 401);
      if (url.endsWith("/api/auth/login")) {
        const body = JSON.parse(String(init?.body));
        if (body.password !== "prism") return json({ detail: "Unknown user or wrong password" }, 401);
        signedIn = true;
        return json({ user: AUTH_CONFIG.users[0] });
      }
      return json({});
    });
    wrap(
      <AuthGate>
        <div>the app</div>
      </AuthGate>,
    );
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.getAllByText(BRAND.expansion).length).toBeGreaterThan(0);
    expect(screen.getByText(BRAND.flow)).toBeTruthy();
    expect(BRAND.flow).toContain("base → master");
    expect(await screen.findByText("Demo password:")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Single sign-on/ }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Platform admin/ }));
    expect((screen.getByLabelText("Username") as HTMLInputElement).value).toBe("admin");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "nope" } });
    fireEvent.submit(screen.getByRole("form", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Unknown user or wrong password");

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "prism" } });
    fireEvent.submit(screen.getByRole("form", { name: "Sign in" }));
    expect(await screen.findByText("the app")).toBeTruthy();
    expect(calls).toContain("POST /api/auth/login");
  });

  it("renders the app when sign-in is turned off", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ enabled: false, user: null }));
    wrap(
      <AuthGate>
        <div>the app</div>
      </AuthGate>,
    );
    expect(await screen.findByText("the app")).toBeTruthy();
  });
});

describe("new domain page", () => {
  it("suggests a name, walks the steps and creates the domain", async () => {
    const posted: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/domains/preview")) {
        const { spec } = JSON.parse(String(init?.body));
        return json({ valid: true, errors: [], yaml: `domain: ${spec.domain}\n` });
      }
      if (url.endsWith("/api/domains") && init?.method === "POST") {
        const { spec } = JSON.parse(String(init.body));
        posted.push(spec);
        return json({ ...spec, origin: "local" });
      }
      return json([]);
    });
    wrap(<NewDomainPage />);
    fireEvent.change(screen.getByLabelText("Display name"), { target: { value: "Treasury Ops" } });
    expect((screen.getByLabelText("Domain name") as HTMLInputElement).value).toBe("treasury_ops");
    fireEvent.change(screen.getByLabelText("Tags"), { target: { value: "cash, liquidity" } });
    await waitFor(() => expect(screen.getByLabelText("Domain spec preview").textContent).toContain("domain: treasury_ops"));
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));

    const cont = screen.getByRole("button", { name: /Continue/ }) as HTMLButtonElement;
    expect(cont.disabled).toBe(true); // an owner is required
    fireEvent.change(screen.getByLabelText("Domain owner"), { target: { value: "Treasury lead" } });
    fireEvent.click(screen.getByRole("button", { name: /Restricted/ }));
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));

    fireEvent.change(screen.getByLabelText("System 1 name"), { target: { value: "bank_statements" } });
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));

    // Repositories (D84): link the domain's GitHub repository and give it the system.
    fireEvent.click(screen.getByRole("button", { name: /Link a repository/ }));
    fireEvent.change(screen.getByLabelText("Repository 1"), { target: { value: "example-org/treasury-aws" } });
    fireEvent.click(screen.getByRole("button", { name: "bank_statements" }));
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
    await waitFor(() => expect((screen.getByRole("button", { name: /Create domain/ }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: /Create domain/ }));

    expect(await screen.findByText(/is ready/)).toBeTruthy();
    expect(posted[0]).toMatchObject({
      domain: "treasury_ops",
      owner: "Treasury lead",
      classification: "restricted",
      tags: ["cash", "liquidity"],
      source_systems: [{ name: "bank_statements", connector: "file_csv" }],
      repositories: [{ name: "default", default: true, repo: "example-org/treasury-aws", systems: ["bank_statements"] }],
    });
    expect(screen.getByRole("link", { name: /Onboard a source object/ }).getAttribute("href")).toBe("#/onboard/treasury_ops");
  });
});
