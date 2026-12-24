// @vitest-environment jsdom
// Asset locks (D171): the lock card on an asset page says who may change it and offers the lead, owner and admin
// actions.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AssetLock, type AssetLockView } from "./AssetLock";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const BASE: AssetLockView = {
  enforced: true, published: true, lock: null, can_edit: false, why: "It is published, so it is read-only.", history: [],
  can_open: false, open_self: null, can_correct: false, can_hand_over: false, can_release: false, builders: ["Data engineer", "Second engineer"],
  lead: "Data engineering technical lead",
};

/** Answers with `view` until a POST, then with `after` (the page reads the lock again after an action). */
function mock(view: AssetLockView, after?: AssetLockView) {
  let posted = false;
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (_u, init) => {
    posted ||= init?.method === "POST";
    return new Response(JSON.stringify(posted ? (after ?? view) : view), { status: 200 });
  });
}

function wrap(kind: "model" | "object" = "model") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AssetLock domain="fin" kind={kind} name="card_daily" />
    </QueryClientProvider>,
  );
}

describe("AssetLock", () => {
  it("shows nothing when locks are off", async () => {
    const fetchMock = mock({ ...BASE, enforced: false, can_edit: true });
    const { container } = wrap();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("an unpublished asset the viewer may not make says so, not published", async () => {
    mock({ ...BASE, published: false, why: "Only a data engineer or the data engineering technical lead can create or change it." });
    wrap();
    expect(await screen.findByText("You cannot change it.")).toBeTruthy();
    expect(screen.getByText(/Only a data engineer/)).toBeTruthy();
  });

  it("the owner hands the lock over to another engineer", async () => {
    const fetchMock = mock({
      ...BASE, can_edit: true, can_hand_over: true, can_release: true, why: null,
      lock: { kind: "model", domain: "fin", name: "card_daily", owner: "Data engineer", reason: "new", request: null, since: "2026-12-20T10:00:00+00:00", by: "Data engineer" },
    });
    wrap();
    expect(await screen.findByText("You hold the lock. Only you can change it now.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Hand over" }));
    expect([...(screen.getByLabelText("Hand over: who") as HTMLSelectElement).options].map((o) => o.value)).toEqual(["Second engineer"]);
    fireEvent.click(screen.getAllByRole("button", { name: /Hand over/ }).at(-1)!);
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, i]) => i?.method === "POST");
      expect(String(post?.[0])).toContain("/hand-over");
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({ to: "Second engineer" });
    });
  });

  it("a published model is read-only and offers Ask for a change", async () => {
    mock(BASE);
    wrap();
    expect(await screen.findByText("Published, so it is read-only.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ask for a change" }).getAttribute("href")).toContain("model=card_daily");
  });

  it("leaves no empty row for buttons when there is nothing to press (D199)", async () => {
    mock(BASE);
    wrap("object");
    await screen.findByText("Published, so it is read-only.");
    const card = screen.getByRole("region", { name: "Asset lock" });
    expect([...card.querySelectorAll("div")].filter((d) => !d.childNodes.length)).toEqual([]);
  });

  it("a locked model names the owner and links the request", async () => {
    mock({
      ...BASE, why: "Data engineer is changing it in REQ-7 since 2026-12-20.",
      lock: { kind: "model", domain: "fin", name: "card_daily", owner: "Data engineer", reason: "request", request: "REQ-7", since: "2026-12-20T10:00:00+00:00", by: "lead" },
      history: [{ event: "locked", by: "lead", time: "2026-12-20T10:00:00+00:00", owner: "Data engineer", request: "REQ-7" }],
    });
    wrap();
    expect(await screen.findByText("Locked: Data engineer is changing it.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open REQ-7" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Ask for a change" })).toBeNull();
    expect(screen.getByText(/Locked to Data engineer for REQ-7 by lead/)).toBeTruthy();
  });

  it("the lead opens a published object for an engineer with a reason", async () => {
    const opened: AssetLockView = {
      ...BASE, can_open: false,
      lock: { kind: "object", domain: "fin", name: "card_daily", owner: "Second engineer", reason: "opened", request: null, since: "2026-12-20T10:00:00+00:00", by: "lead", note: "A new column." },
    };
    const fetchMock = mock({ ...BASE, can_open: true }, opened);
    wrap("object");
    fireEvent.click(await screen.findByRole("button", { name: "Open for a change" }));
    fireEvent.change(screen.getByLabelText("Open for a change: who"), { target: { value: "Second engineer" } });
    fireEvent.change(screen.getByLabelText("Why must it change?"), { target: { value: "A new column." } });
    fireEvent.click(screen.getAllByRole("button", { name: /Open for a change/ }).at(-1)!);
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, i]) => i?.method === "POST");
      expect(String(post?.[0])).toContain("/locks/object/card_daily/open");
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({ engineer: "Second engineer", reason: "A new column.", no_engineer: "" });
    });
    expect(await screen.findByText("Why: A new column.")).toBeTruthy();
  });

  it("the lead picks themselves only with a reason why no engineer is available", async () => {
    const fetchMock = mock({ ...BASE, can_open: true, open_self: "Data engineering lead" });
    wrap("object");
    fireEvent.click(await screen.findByRole("button", { name: "Open for a change" }));
    const who = screen.getByLabelText("Open for a change: who") as HTMLSelectElement;
    expect(who.value).toBe("Data engineer");
    expect(screen.queryByLabelText("Why is no engineer available?")).toBeNull();
    fireEvent.change(who, { target: { value: "Data engineering lead" } });
    fireEvent.change(screen.getByLabelText("Why must it change?"), { target: { value: "Set the speed." } });
    const send = screen.getAllByRole("button", { name: /Open for a change/ }).at(-1)! as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Why is no engineer available?"), { target: { value: "Both are on leave." } });
    fireEvent.click(send);
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, i]) => i?.method === "POST");
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({ engineer: "Data engineering lead", reason: "Set the speed.", no_engineer: "Both are on leave." });
    });
  });

  it("the person who published it corrects it with a reason", async () => {
    const fetchMock = mock({ ...BASE, can_correct: true });
    wrap("object");
    fireEvent.click(await screen.findByRole("button", { name: "Correct it" }));
    fireEvent.change(screen.getByLabelText("What must be corrected?"), { target: { value: "Wrong column name." } });
    fireEvent.click(screen.getAllByRole("button", { name: /Correct it/ }).at(-1)!);
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, i]) => i?.method === "POST");
      expect(String(post?.[0])).toContain("/locks/object/card_daily/correct");
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({ reason: "Wrong column name." });
    });
  });

  it("an admin releases someone's lock only with a reason", async () => {
    const fetchMock = mock({
      ...BASE, can_release: true,
      lock: { kind: "model", domain: "fin", name: "card_daily", owner: "Data engineer", reason: "new", request: null, since: "2026-12-20T10:00:00+00:00", by: "Data engineer" },
    });
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: "Release the lock" }));
    const send = screen.getAllByRole("button", { name: /Release the lock/ }).at(-1)! as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Why does the lock go/), { target: { value: "They are away this week." } });
    fireEvent.click(send);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/release") && i?.method === "POST")).toBe(true));
  });
});
