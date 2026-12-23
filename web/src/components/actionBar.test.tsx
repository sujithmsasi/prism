// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ActionBar } from "./ActionBar";
import { FileOnboarding } from "../pages/OnboardWizard";
import { SpecEditor, nextStepHint } from "../editor/SpecEditor";
import { queryClient } from "../queries";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const bar = (name: string) => screen.getByRole("region", { name });

describe("ActionBar", () => {
  it("stays in place while nothing runs, and sticks to the bottom while work runs, with the time taken", () => {
    vi.useFakeTimers();
    const view = (working: string | null) => (
      <ActionBar label="Draft" working={working} workingNote="The editor opens when it is ready." status="Pick one.">
        <button>Go</button>
      </ActionBar>
    );
    const { rerender } = render(view(null));
    expect(bar("Draft").dataset.sticky).toBe("false");
    expect(bar("Draft").textContent).toContain("Pick one.");
    rerender(view("Drafting with AI"));
    expect(bar("Draft").dataset.sticky).toBe("true");
    expect(bar("Draft").className).toContain("sticky");
    act(() => vi.advanceTimersByTime(12_000));
    expect(bar("Draft").textContent).toContain("Drafting with AI… 12s");
    expect(bar("Draft").textContent).toContain("The editor opens when it is ready.");
    rerender(view(null));
    expect(bar("Draft").dataset.sticky).toBe("false");
  });

  it("keeps a failure in view, in plain words", () => {
    render(
      <ActionBar label="Draft" error={new Error("500: Internal Server Error")}>
        <button>Go</button>
      </ActionBar>,
    );
    expect(bar("Draft").dataset.sticky).toBe("true");
    expect(within(bar("Draft")).getByRole("alert").textContent).toBe("Something went wrong inside PRISM. The details are on the App logs page.");
  });

  it("can stay at the bottom all the time", () => {
    render(
      <ActionBar label="Next" sticky="always">
        <button>Save</button>
      </ActionBar>,
    );
    expect(bar("Next").dataset.sticky).toBe("true");
  });
});

describe("Draft the spec on file onboarding", () => {
  const profile = {
    sample: { id: "s1", name: "payout_summary.csv", size: 10, sha256: "h", uploaded: "" },
    rows: 3,
    columns: [{ header: "Payout Ref", name: "payout_ref", type: "string", nulls: 0, null_rate: 0, distinct: 3, examples: ["a"], max_length: 1, pattern: null }],
    candidate_key: ["Payout Ref"],
  };

  function mockApi(onboard: () => Promise<Response>) {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      const ok = (body: unknown) => new Response(JSON.stringify(body));
      if (url.endsWith("/api/domains/fin")) {
        return ok({ domain: "fin", owner: "o", objects: [], source_systems: [{ name: "adyen", methods: [{ connector: "file_csv", landing_location: "landing/fin/adyen/" }] }] });
      }
      if (url.includes("/api/samples/synthetic/")) return ok(profile.sample);
      if (url.endsWith("/api/samples/s1/profile")) return ok(profile);
      if (url.startsWith("/api/onboard/suggest")) return ok({ object: "payout_summary", file_pattern: "payout_summary_*.csv", loaded_before: [] });
      if (url.endsWith("/api/ai/status")) return ok({ provider: "anthropic", model: "claude-opus-5-5", available: true, reason: null });
      if (url.endsWith("/api/onboard")) return onboard();
      return ok({});
    });
  }

  async function profileSample() {
    render(
      <QueryClientProvider client={queryClient}>
        <FileOnboarding domain="fin" system="adyen" />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Use the synthetic payout sample/ }));
    await screen.findByRole("button", { name: /Draft with AI and open the editor/ });
  }

  it("keeps the Draft buttons stuck to the bottom of the window until the AI draft is ready", async () => {
    let finish: (r: Response) => void = () => {};
    mockApi(() => new Promise<Response>((resolve) => (finish = resolve)));
    await profileSample();
    const footer = bar("Draft the spec");
    expect(footer.dataset.sticky).toBe("false");
    expect(within(footer).getByRole("button", { name: /Rule-based draft/ })).toBeTruthy();

    fireEvent.click(within(footer).getByRole("button", { name: /Draft with AI and open the editor/ }));
    await waitFor(() => expect(bar("Draft the spec").dataset.sticky).toBe("true"));
    expect(bar("Draft the spec").textContent).toContain("Drafting with AI…");
    expect(bar("Draft the spec").textContent).toContain("This can take up to a minute. The editor opens when the draft is ready.");
    expect((within(bar("Draft the spec")).getByRole("button", { name: /Rule-based draft/ }) as HTMLButtonElement).disabled).toBe(true);

    await act(async () => finish(new Response(JSON.stringify({ id: "d1" }))));
    await waitFor(() => expect(window.location.hash).toBe("#/objects/fin/payout_summary/edit"));
  });

  it("shows a failed draft in the bar, which stays in view, and clears it on the next try", async () => {
    let calls = 0;
    mockApi(async () => (++calls === 1 ? new Response(JSON.stringify({ detail: "The model did not answer in time.", request_id: "r1" }), { status: 504 }) : new Promise<Response>(() => {})));
    await profileSample();
    fireEvent.click(screen.getByRole("button", { name: /Draft with AI and open the editor/ }));
    const alert = await within(bar("Draft the spec")).findByRole("alert");
    expect(alert.textContent).toContain("The model did not answer in time.");
    expect(within(alert).getByRole("link", { name: "Details in App logs" }).getAttribute("href")).toContain("r1");
    expect(bar("Draft the spec").dataset.sticky).toBe("true");
    // shown once, in the bar, not again at the top of the page
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: /Rule-based draft/ }));
    await waitFor(() => expect(within(bar("Draft the spec")).queryByRole("alert")).toBeNull());
    expect(bar("Draft the spec").textContent).toContain("Writing the rule-based draft…");
  });
});

describe("Spec editor action bar", () => {
  const spec = {
    spec_version: 1, domain: "fin", object: "payouts", description: null, owner: "o",
    source: { system: "adyen", connector: "file_csv", location: "l", file_pattern: "*.csv" },
    columns: [{ name: "payout_reference", source: "Payout Reference", type: "string", required: true }],
    key: ["payout_reference"], key_description: null, tests: { generated: [], business: [] }, tags: [], group: null,
    freshness_tier: "end_of_day", load_mode: "incremental_file", schema_change: "stop_and_flag",
    datalake: { history: "scd2" }, base: { enabled: false, history: "scd1", dedupe: "exact_duplicates" },
  };
  const draft = {
    id: "d1", kind: "object", domain: "fin", object: "payouts", base_version: null, spec, status: "draft", source: "onboard",
    source_event: null, valid: true, errors: [], change: { kind: "new" }, author: "a", created: "t", updated: "t",
    approved_by: null, approved_at: null, published_version: null, published_at: null, yaml: "x", live_yaml: "",
    drafter: "rules", review: null, ai: null,
  };

  function renderEditor() {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const ok = (body: unknown) => new Response(JSON.stringify(body));
      if (method === "GET" && url.endsWith("/api/objects/fin/payouts")) return new Response('"not found"', { status: 404 });
      if (url.endsWith("/drafts")) return ok(draft);
      if (url.endsWith("/api/spec/preview")) return ok({ valid: true, errors: [], yaml: "x", change: { kind: "new" } });
      if (url.endsWith("/approve")) return ok({ ...draft, status: "approved" });
      return ok({});
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <SpecEditor domain="fin" object="payouts" event={null} />
      </QueryClientProvider>,
    );
  }

  it("keeps Discard and the next step in a bar stuck to the bottom, not only at the top", async () => {
    renderEditor();
    const approve = await screen.findByRole("button", { name: /Approve/ });
    const next = bar("Next step for this draft");
    expect(next.dataset.sticky).toBe("true");
    expect(next.contains(approve)).toBe(true);
    expect(within(next).getByRole("button", { name: /Discard draft/ })).toBeTruthy();
    // one Approve and one Discard on the page, so nothing is shown twice
    expect(screen.getAllByRole("button", { name: /Approve/ })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: /Discard draft/ })).toHaveLength(1);
    await waitFor(() => expect(next.textContent).toContain("Draft saved and checked. Approve it when it is right."));
  });

  it("moves on to Publish in the same bar after Approve", async () => {
    renderEditor();
    const approve = (await screen.findByRole("button", { name: /Approve/ })) as HTMLButtonElement;
    await waitFor(() => expect(approve.disabled).toBe(false));
    fireEvent.click(approve);
    const publish = await screen.findByRole("button", { name: /Publish version 1/ });
    expect(bar("Next step for this draft").contains(publish)).toBe(true);
    expect(bar("Next step for this draft").textContent).toContain("Approved. Publish to make version 1 the live spec.");
  });
});

describe("nextStepHint", () => {
  const base = { status: "draft" as const, dirty: false, problems: 0, checked: true, changeKind: "compatible", confirmBreaking: false, unseenOk: true, allTicked: true, nextVersion: 3 };
  it("says what stops the next step, in order", () => {
    expect(nextStepHint({ ...base, dirty: true })).toBe("You have changes that are not saved. Save the draft to keep them.");
    expect(nextStepHint({ ...base, checked: false })).toBe("PRISM is checking the draft.");
    expect(nextStepHint({ ...base, problems: 2 })).toBe("Fix 2 problems in the form, then save again.");
    expect(nextStepHint({ ...base, changeKind: "none" })).toBe("Nothing changed from the live spec, so there is nothing to approve.");
    expect(nextStepHint({ ...base, changeKind: "breaking" })).toContain("Tick the box under Breaking change");
    expect(nextStepHint({ ...base, unseenOk: false })).toContain("No file has the new column.");
    expect(nextStepHint({ ...base, allTicked: false })).toBe("Tick each item under Check these things first, then approve.");
    expect(nextStepHint(base)).toBe("Draft saved and checked. Approve it when it is right.");
    expect(nextStepHint({ ...base, status: "approved" })).toBe("Approved. Publish to make version 3 the live spec.");
  });
});
