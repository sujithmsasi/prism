// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { SalesforceConnection, SalesforceFlow, SalesforceObject } from "../api";
import { SalesforceTab, emptySfForm, filterSfObjects, isSignIn, sameApp, sfMissing, sfObjectName, sfPage, sfPayload } from "./SalesforceSource";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const FLOWS: SalesforceFlow[] = [
  { id: "client_credentials", label: "Client credentials", recommended: true, needs: ["instance_url", "client_id", "client_secret"], hint: "Server to server." },
  { id: "jwt_bearer", label: "JWT bearer (certificate)", recommended: true, needs: ["instance_url", "client_id", "username", "private_key"], hint: "Certificate." },
  { id: "refresh_token", label: "Sign in with Salesforce (browser)", recommended: true, sign_in: true, needs: ["instance_url", "client_id", "refresh_token"], hint: "Sign in in the window that opens." },
  {
    id: "password", label: "Username and password (retiring)", recommended: false, needs: ["instance_url", "client_id", "client_secret", "username", "password"],
    hint: "Salesforce retires this flow for connected apps on 2027-02-20.", retires: "2027-02-20",
  },
];

const conn = (configured: boolean, extra: Partial<SalesforceConnection> = {}): SalesforceConnection => ({
  system: "crm", connection_ref: "PRISM_CRM_URL", configured, source: configured ? ".env" : null, error: null, is_demo: false,
  details: configured
    ? { flow: "client_credentials", instance_url: "https://example.my.salesforce.com", client_id: "…7890", username: "", audience: "", api_version: "",
        private_key_file: "", set: { client_secret: true, password: false, security_token: false, refresh_token: false, private_key: false } }
    : null,
  flow_label: configured ? "Client credentials" : null, warning: null, flows: FLOWS, api_version: "68.0", demo_url: "mock://demo-org", ...extra,
});

const o = (name: string, extra: Partial<SalesforceObject> = {}): SalesforceObject => ({
  name, label: name, custom: name.endsWith("__c"), category: name.endsWith("__c") ? "custom" : "standard", replicateable: true, cdc: false,
  rows: 100, object: null, draft_id: null, draft_object: null, ...extra,
});

const OBJECTS = [
  o("Account", { cdc: true, object: "account" }),
  o("AccountHistory", { category: "history" }),
  o("Invoice__c", { cdc: true, label: "Invoice" }),
  o("Payment__c", { label: "Payment" }),
  o("Opportunity", { draft_id: "d1", draft_object: "opportunity" }),
];

describe("salesforce form helpers", () => {
  it("lists what each flow still needs, counting saved values while the URL is unchanged", () => {
    expect(emptySfForm(null).flow).toBe("refresh_token"); // Sign in with Salesforce first (D111)
    expect(sfMissing(emptySfForm(null), FLOWS, null)).toEqual(["instance URL"]);
    expect(sfMissing({ flow: "refresh_token", instance_url: "https://x.my.salesforce.com" }, FLOWS, null)).toEqual([]);
    expect(sfMissing({ flow: "client_credentials", instance_url: "" }, FLOWS, null)).toEqual(["instance URL", "consumer key", "consumer secret"]);
    expect(sfMissing({ flow: "jwt_bearer", instance_url: "https://x.my.salesforce.com" }, FLOWS, null)).toEqual(["consumer key", "username", "private key"]);
    const saved = conn(true);
    expect(sfMissing(emptySfForm(saved), FLOWS, saved)).toEqual([]);
    expect(sfMissing({ flow: "client_credentials", instance_url: "https://other.my.salesforce.com" }, FLOWS, saved)).toEqual(["consumer key", "consumer secret"]);
    expect(sfMissing({ flow: "password", instance_url: "" }, FLOWS, saved)).toEqual(["username", "password"]);
  });
  it("signs in through the window unless a refresh token is pasted", () => {
    expect(isSignIn({ flow: "refresh_token", instance_url: "https://x" })).toBe(true);
    expect(isSignIn({ flow: "refresh_token", instance_url: "https://x", refresh_token: "5Aep" })).toBe(false);
    expect(isSignIn({ flow: "client_credentials" })).toBe(false);
  });
  it("hears the localhost callback window from a tab on 127.0.0.1, and nothing else", () => {
    const here = new URL("http://127.0.0.1:8010/");
    expect(sameApp("http://localhost:8010", here)).toBe(true);
    expect(sameApp("http://127.0.0.1:8010", here)).toBe(true);
    expect(sameApp("http://localhost:8011", here)).toBe(false);
    expect(sameApp("https://localhost:8010", here)).toBe(false);
    expect(sameApp("http://evil.example:8010", here)).toBe(false);
  });
  it("sends only the fields typed in, so blanks keep saved secrets", () => {
    expect(sfPayload({ flow: "client_credentials", instance_url: " ", client_id: "abc", client_secret: "" })).toEqual({ flow: "client_credentials", client_id: "abc" });
  });
  it("names objects like the import does", () => {
    expect(sfObjectName("LeadStatus")).toBe("lead_status");
    expect(sfObjectName("Invoice_Line__c")).toBe("invoice_line");
    expect(sfObjectName("Account")).toBe("account");
  });

  it("pages a long object list, clamping a page past the end", () => {
    const items = Array.from({ length: 1460 }, (_, i) => i);
    const first = sfPage(items, 0);
    expect([first.items.length, first.pages, first.from, first.to]).toEqual([50, 30, 1, 50]);
    const last = sfPage(items, 99);
    expect([last.page, last.items.length, last.from, last.to]).toEqual([29, 10, 1451, 1460]);
    expect(sfPage([], 0)).toMatchObject({ pages: 1, from: 0, to: 0 });
  });

  it("filters by kind, text and change event channel", () => {
    expect(filterSfObjects(OBJECTS, "", "main", "bulk_api").map((x) => x.name)).toEqual(["Account", "Invoice__c", "Payment__c", "Opportunity"]);
    expect(filterSfObjects(OBJECTS, "", "custom", "bulk_api").map((x) => x.name)).toEqual(["Invoice__c", "Payment__c"]);
    expect(filterSfObjects(OBJECTS, "", "all", "pubsub_api").map((x) => x.name)).toEqual(["Account", "Invoice__c"]);
    expect(filterSfObjects(OBJECTS, "invoice", "all", "bulk_api").map((x) => x.name)).toEqual(["Invoice__c"]);
  });
});

let named: { name: string; connection_ref: string; description: null; configured: boolean }[] = [];

function mockApi(configured: boolean) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.endsWith("/salesforce/connections") && (init?.method ?? "GET") === "POST") return new Response(JSON.stringify({ name: "crm", methods: [] }));
    if (url.endsWith("/salesforce/connections")) return new Response(JSON.stringify(named));
    if (url.endsWith("/salesforce/connection") || url.endsWith("/salesforce/connection?connection=service_org")) return new Response(JSON.stringify(conn(configured)));
    if (url.endsWith("/salesforce/connection/test")) return new Response(JSON.stringify({ ok: true, message: "Signed in with client credentials: 7 queryable objects (API v68.0)", objects: 7, warning: null }));
    if (url.includes("/salesforce/objects"))
      return new Response(JSON.stringify({ system: "crm", instance_url: "https://example.my.salesforce.com", api_version: "68.0", is_demo: false, objects: OBJECTS }));
    if (url.endsWith("/salesforce/sign-in") && (init?.method ?? "GET") === "GET")
      return new Response(JSON.stringify({ configured: true, client_id: "…ab12", callback_url: "http://localhost:8000/api/salesforce/oauth/callback", scope: "api refresh_token" }));
    if (url.endsWith("/salesforce/sign-in"))
      return new Response(JSON.stringify({ state: "st1", authorize_url: "https://example.my.salesforce.com/services/oauth2/authorize?state=st1", callback_url: "x", expires_in: 600 }));
    if (url.includes("/api/salesforce/oauth/status/st1")) return new Response(JSON.stringify({ status: "done", message: "Signed in as ana@example.com", username: "ana@example.com" }));
    if (url.includes("/salesforce/import"))
      return new Response(JSON.stringify({ results: [{ name: "Invoice__c", api: "pubsub_api", status: "drafted", object: "invoice", draft_id: "x", message: "drafted" }] }));
    return new Response("{}");
  });
  return calls;
}

function renderTab() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SalesforceTab domain="finance_accounting" system="crm" />
    </QueryClientProvider>,
  );
}

describe("SalesforceTab", () => {
  it("asks for the sign-in first and offers the demo org", async () => {
    const calls = mockApi(false);
    renderTab();
    expect(await screen.findByText("No connection yet")).toBeTruthy();
    expect(await screen.findByRole("button", { name: /Use the demo org/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Sign in with Salesforce/ })).toBeTruthy();
    expect(screen.getByText(/Still needed: instance URL/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Sign-in flow"), { target: { value: "password" } });
    expect(screen.getByText(/retires this flow for connected apps on 2027-02-20/)).toBeTruthy();
    expect(screen.getByLabelText(/Security token/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Sign-in flow"), { target: { value: "client_credentials" } });
    fireEvent.change(screen.getByLabelText("Instance URL"), { target: { value: "https://example.my.salesforce.com" } });
    fireEvent.change(screen.getByLabelText("Consumer key"), { target: { value: "key" } });
    fireEvent.change(screen.getByLabelText(/Consumer secret/), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
      details: { flow: "client_credentials", instance_url: "https://example.my.salesforce.com", client_id: "key", client_secret: "secret" },
    });
  });

  it("signs in with Salesforce in a window and saves nothing from the browser", async () => {
    const calls = mockApi(false);
    const popup = { location: { href: "" }, close: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    renderTab();
    expect(await screen.findByText(/callback URL must include/)).toBeTruthy();
    expect(screen.getByText("http://localhost:8000/api/salesforce/oauth/callback")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Instance URL"), { target: { value: "https://example.my.salesforce.com" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign in with Salesforce/ }));
    expect(open).toHaveBeenCalled();
    expect(await screen.findByText(/Finish signing in to Salesforce/)).toBeTruthy();
    await waitFor(() => expect(popup.location.href).toContain("/services/oauth2/authorize"));
    const start = calls.find((c) => c.method === "POST" && c.url.endsWith("/salesforce/sign-in"));
    expect(start?.body).toEqual({ instance_url: "https://example.my.salesforce.com" });
    window.dispatchEvent(new MessageEvent("message", { origin: window.location.origin, data: { type: "prism-salesforce-sign-in", state: "st1", status: "done" } }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/salesforce/connection/test"))).toBe(true));
    expect(calls.some((c) => c.method === "PUT")).toBe(false); // the server saved the refresh token, not the page
  });

  it("switches between named connections and imports through the chosen one (D124)", async () => {
    named = [
      { name: "default", connection_ref: "PRISM_CRM_URL", description: null, configured: true },
      { name: "service_org", connection_ref: "PRISM_CRM_SERVICE_ORG_URL", description: null, configured: true },
    ];
    const calls = mockApi(true);
    renderTab();
    fireEvent.click(await screen.findByRole("button", { name: "service_org" }));
    fireEvent.click(await screen.findByRole("button", { name: /Browse the org's objects/ }));
    await screen.findByText("Invoice__c");
    expect(calls.some((c) => c.url.endsWith("/salesforce/objects?connection=service_org"))).toBe(true);
    fireEvent.click(screen.getByLabelText("Select Invoice__c"));
    fireEvent.click(screen.getByText(/as drafts/));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/salesforce/import?connection=service_org"))).toBe(true));
    named = [];
  });

  it("adds a named connection", async () => {
    const calls = mockApi(true);
    renderTab();
    fireEvent.click(await screen.findByRole("button", { name: /Add a connection/ }));
    fireEvent.change(screen.getByLabelText("New connection name"), { target: { value: "service_org" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/salesforce/connections") && c.method === "POST")?.body).toEqual({ name: "service_org", description: null }));
  });

  it("opens without reading the org's objects", async () => {
    const calls = mockApi(true);
    renderTab();
    await screen.findByRole("button", { name: /Browse the org's objects/ });
    expect(screen.getByText(/In PRISM from this system/)).toBeTruthy();
    expect(calls.some((c) => c.url.endsWith("/salesforce/objects"))).toBe(false);
  });

  it("lists objects, marks imported ones and imports with the chosen API", async () => {
    const calls = mockApi(true);
    renderTab();
    // nothing is read from the org until asked: the tab opens on the objects already in PRISM
    fireEvent.click(await screen.findByRole("button", { name: /Browse the org's objects/ }));
    expect(await screen.findByText("In PRISM · account")).toBeTruthy();
    expect(calls.filter((c) => c.url.endsWith("/salesforce/objects"))).toHaveLength(1);
    expect(screen.getByText("Draft · opportunity")).toBeTruthy();
    expect(screen.queryByText("AccountHistory")).toBeNull(); // history objects are under All
    // the list's counts are Salesforce's cached snapshot, so the column says they are approximate
    expect(screen.getByText("Records (approx.)").getAttribute("title")).toMatch(/cached record count/);
    fireEvent.change(screen.getByLabelText("Import with"), { target: { value: "pubsub_api" } });
    expect(screen.queryByText("Payment__c")).toBeNull(); // no change event channel
    fireEvent.click(screen.getByLabelText("Select Invoice__c"));
    fireEvent.click(screen.getByText(/as drafts/));
    expect(await screen.findByText("Imported 1 of 1 objects")).toBeTruthy();
    expect(calls.find((c) => c.url.endsWith("/salesforce/import"))?.body).toEqual({ objects: [{ name: "Invoice__c", api: "pubsub_api" }], publish: false });
  });

  it("imports with AppFlow and says what publishing needs", async () => {
    const calls = mockApi(true);
    renderTab();
    fireEvent.click(await screen.findByRole("button", { name: /Browse the org's objects/ }));
    expect(await screen.findByText("In PRISM · account")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Import with"), { target: { value: "appflow" } });
    expect(screen.getByText(/generated AppFlow flow that runs daily/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Select Invoice__c"));
    fireEvent.click(screen.getByText(/as drafts/));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/salesforce/import"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/salesforce/import"))?.body).toEqual({ objects: [{ name: "Invoice__c", api: "appflow" }], publish: false });
  });
});
