// @vitest-environment jsdom
// Settings > Access (D169): roles and rules, the groups PRISM proposes to IS, and the mock directory.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AccessSettingsPage, type AccessView } from "./AccessSettings";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const VIEW: AccessView = {
  source: "mock",
  sources: [{ id: "prism", label: "PRISM sign-in users" }, { id: "mock", label: "Mock directory" }],
  role_mode: true,
  roles: [{ id: "de_lead", label: "Data engineering technical lead", does: "Accepts intent and spec." }],
  policies: [{ step: "Review", who: "The area lead", blocked: "Anyone who built the request" }],
  areas: [{ area: "Mart model", approver_label: "Data science lead", builder_label: "Data scientist" }],
  groups: [
    { name: "PRISM-ADMIN", role: "admin", role_label: "Platform admin", domain: null, does: "x", real_name: null, sent: null, seen: null, status: "Proposed" },
    { name: "PRISM-FIN-ENGINEER", role: "engineer", role_label: "Data engineer", domain: "fin", does: "x", real_name: "CORP-ENG", sent: "t", seen: "t", status: "Active" },
  ],
  mock_users: [{ id: "e100101", name: "Data engineer", role_labels: ["Data engineer"], groups: ["PRISM-FIN-ENGINEER"] }],
  request_types: [
    { id: "new_asset", label: "New asset", use_for: "A new model.", enabled: true, steps: [], steps_label: "Capture, Intent review" },
    { id: "emergency", label: "Emergency", use_for: "A broken load.", enabled: true, steps: [], steps_label: "Capture, Build, Verify, Live, then Review within 2 days", review_within_days: 2 },
  ],
};

function wrap() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AccessSettingsPage />
    </QueryClientProvider>,
  );
}

describe("AccessSettingsPage", () => {
  it("edits a request type once for everyone (D170)", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(VIEW), { status: 200 }));
    wrap();
    const row = await screen.findByLabelText("Request type Emergency");
    expect(row.textContent).toContain("then Review within 2 days");
    expect((screen.getByLabelText("New asset is on") as HTMLInputElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Review Emergency within days"), { target: { value: "5" } });
    fireEvent.click(row.querySelector("button")!);
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/api/access/request-types/emergency"));
      expect(call && JSON.parse(String(call[1]?.body))).toEqual({ use_for: "A broken load.", review_within_days: 5 });
    });
  });


  it("shows the rules, the groups with their status, the mock users and the CSV for IS", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/access/groups/sent")) {
        expect(JSON.parse(String(init?.body))).toEqual({ names: ["PRISM-ADMIN"] });
      }
      return new Response(JSON.stringify(VIEW), { status: 200 });
    });
    wrap();
    expect(await screen.findByText("Steps are locked to roles")).toBeTruthy();
    expect(screen.getByLabelText("Who may do each step").textContent).toContain("Anyone who built the request");
    expect(screen.getByLabelText("Who approves and who builds").textContent).toContain("Data science lead");
    expect(screen.getByLabelText("Group PRISM-FIN-ENGINEER").textContent).toContain("Active");
    expect(screen.getByLabelText("Mock users").textContent).toContain("e100101");
    expect(screen.getByRole("link", { name: /Download for IS/ }).getAttribute("href")).toBe("/api/access/groups.csv");
    fireEvent.click(screen.getByRole("button", { name: /Mark 1 as sent to IS/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/api/access/groups/sent"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Real name for PRISM-ADMIN"), { target: { value: "CORP-ADMINS" } });
    fireEvent.click(within(screen.getByLabelText("Group PRISM-ADMIN")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/api/access/groups/PRISM-ADMIN") && i?.method === "PUT")).toBe(true));
  });
});
