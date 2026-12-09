// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { SalesforceConnection, SalesforceFlow, SalesforceObject } from "../api";
import { SalesforceTab, emptySfForm, filterSfObjects, sfMissing, sfPayload } from "./SalesforceSource";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const FLOWS: SalesforceFlow[] = [
  { id: "client_credentials", label: "Client credentials", recommended: true, needs: ["instance_url", "client_id", "client_secret"], hint: "Server to server." },
  { id: "jwt_bearer", label: "JWT bearer (certificate)", recommended: true, needs: ["instance_url", "client_id", "username", "private_key"], hint: "Certificate." },
  { id: "refresh_token", label: "Refresh token", recommended: false, needs: ["instance_url", "client_id", "refresh_token"], hint: "Web server flow." },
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
    expect(sfMissing(emptySfForm(null), FLOWS, null)).toEqual(["instance URL", "consumer key", "consumer secret"]);
    expect(sfMissing({ flow: "jwt_bearer", instance_url: "https://x.my.salesforce.com" }, FLOWS, null)).toEqual(["consumer key", "username", "private key"]);
    const saved = conn(true);
    expect(sfMissing(emptySfForm(saved), FLOWS, saved)).toEqual([]);
    expect(sfMissing({ flow: "client_credentials", instance_url: "https://other.my.salesforce.com" }, FLOWS, saved)).toEqual(["consumer key", "consumer secret"]);
    expect(sfMissing({ flow: "password", instance_url: "" }, FLOWS, saved)).toEqual(["username", "password"]);
  });
  it("sends only the fields typed in, so blanks keep saved secrets", () => {
    expect(sfPayload({ flow: "client_credentials", instance_url: " ", client_id: "abc", client_secret: "" })).toEqual({ flow: "client_credentials", client_id: "abc" });
  });
  it("filters by kind, text and change event channel", () => {
    expect(filterSfObjects(OBJECTS, "", "main", "bulk_api").map((x) => x.name)).toEqual(["Account", "Invoice__c", "Payment__c", "Opportunity"]);
    expect(filterSfObjects(OBJECTS, "", "custom", "bulk_api").map((x) => x.name)).toEqual(["Invoice__c", "Payment__c"]);
    expect(filterSfObjects(OBJECTS, "", "all", "pubsub_api").map((x) => x.name)).toEqual(["Account", "Invoice__c"]);
    expect(filterSfObjects(OBJECTS, "invoice", "all", "bulk_api").map((x) => x.name)).toEqual(["Invoice__c"]);
  });
});

function mockApi(configured: boolean) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.endsWith("/salesforce/connection")) return new Response(JSON.stringify(conn(configured)));
    if (url.endsWith("/salesforce/connection/test")) return new Response(JSON.stringify({ ok: true, message: "Signed in with client credentials: 7 queryable objects (API v68.0)", objects: 7, warning: null }));
    if (url.endsWith("/salesforce/objects"))
      return new Response(JSON.stringify({ system: "crm", instance_url: "https://example.my.salesforce.com", api_version: "68.0", is_demo: false, objects: OBJECTS }));
    if (url.endsWith("/salesforce/import"))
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
    expect(screen.getByText(/Still needed: instance URL, consumer key, consumer secret/)).toBeTruthy();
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

  it("lists objects, marks imported ones and imports with the chosen API", async () => {
    const calls = mockApi(true);
    renderTab();
    expect(await screen.findByText("In PRISM · account")).toBeTruthy();
    expect(screen.getByText("Draft · opportunity")).toBeTruthy();
    expect(screen.queryByText("AccountHistory")).toBeNull(); // history objects are under All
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
    expect(await screen.findByText("In PRISM · account")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Import with"), { target: { value: "appflow" } });
    expect(screen.getByText(/generated AppFlow flow that runs daily/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Select Invoice__c"));
    fireEvent.click(screen.getByText(/as drafts/));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/salesforce/import"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/salesforce/import"))?.body).toEqual({ objects: [{ name: "Invoice__c", api: "appflow" }], publish: false });
  });
});
