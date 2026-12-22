// @vitest-environment jsdom
// Edit spec on a published object while roles are on (D171): the page shows the lock card with the lead's button,
// not only an error.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { api } from "../api";
import { queryClient } from "../queries";
import { href } from "../router";
import { locksApi, type AssetLockView } from "../components/AssetLock";
import { SpecEditor } from "./SpecEditor";

const READ_ONLY: AssetLockView = {
  enforced: true, published: true, lock: null, can_edit: false, history: [],
  why: "It is published, so it is read-only. As the data engineering technical lead, you can open it for an engineer.",
  can_open: true, can_hand_over: false, can_release: false, builders: ["Data engineer", "Second engineer"],
  lead: "Data engineering technical lead",
};
const OPENED: AssetLockView = {
  ...READ_ONLY, can_open: false, why: "Data engineer has been changing it.",
  lock: { kind: "object", domain: "d", name: "o", owner: "Data engineer", reason: "opened", request: null, since: "2026-12-22T10:00:00+00:00", by: "lead", note: "Add the speed settings." },
};

afterEach(() => {
  cleanup();
  queryClient.clear();
  vi.restoreAllMocks();
});

function open(event: string | null = null) {
  vi.spyOn(api, "object").mockResolvedValue({ spec: null, yaml: "" } as never);
  vi.spyOn(api, "startDraft").mockRejectedValue(new Error("409: Ingestion object o is published, so it is read-only."));
  render(
    <QueryClientProvider client={queryClient}>
      <SpecEditor domain="d" object="o" event={event} />
    </QueryClientProvider>,
  );
}

describe("SpecEditor on an object the person may not change now", () => {
  it("lets the lead open it for an engineer from this page", async () => {
    vi.spyOn(locksApi, "get").mockResolvedValue(READ_ONLY);
    const post = vi.spyOn(locksApi, "open").mockResolvedValue(OPENED);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Open for a change" }));
    fireEvent.change(screen.getByLabelText("Why must it change?"), { target: { value: "Add the speed settings." } });
    vi.spyOn(locksApi, "get").mockResolvedValue(OPENED);
    fireEvent.click(screen.getAllByRole("button", { name: /Open for a change/ }).at(-1)!);
    expect(await screen.findByText("Locked: Data engineer is changing it.")).toBeTruthy();
    expect(post).toHaveBeenCalledWith("d", "object", "o", "Data engineer", "Add the speed settings.");
    expect(screen.getByRole("link", { name: /Back to the object/ }).getAttribute("href")).toBe(href.object("d", "o"));
  });

  it("shows the lock, not a schema change message, when it was opened from a flag", async () => {
    vi.spyOn(locksApi, "get").mockResolvedValue(READ_ONLY);
    open("b1");
    expect(await screen.findByText("Published, so it is read-only.")).toBeTruthy();
    expect(screen.queryByText("No draft for this schema change")).toBeNull();
  });

  it("still shows the error when no lock is the reason", async () => {
    vi.spyOn(locksApi, "get").mockResolvedValue({ ...READ_ONLY, enforced: false, can_edit: true });
    open();
    expect(await screen.findByText(/is published, so it is read-only/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Asset lock" })).toBeNull();
  });
});
