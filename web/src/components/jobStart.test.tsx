// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { JobStart } from "../api";
import { JobStartRow, jobStartText } from "./DomainRepoPublish";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const options: JobStart["options"] = [
  { value: "orchestrator", label: "Orchestrator (Control-M) invokes it" },
  { value: "file_arrival", label: "A new landing file starts it" },
];
const byDefault: JobStart = {
  start: "orchestrator",
  default: "orchestrator",
  applies: true,
  set_by: null,
  set_at: null,
  options,
  datalake_every: null,
  datalake_waits: "One JSON file fills more than one table.",
  live_marts: [],
};

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("Lambda start per object (D113)", () => {
  it("says who starts the job and where failures go", () => {
    expect(jobStartText("orchestrator")).toContain("Control-M");
    expect(jobStartText("file_arrival")).toContain("AlertTopicArn");
  });

  it("shows the orchestrator by default and saves file arrival", async () => {
    const puts: { url: string; body: unknown }[] = [];
    let current = byDefault;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      if (init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        puts.push({ url: String(input), body });
        current = { ...byDefault, start: body.start };
      }
      return new Response(JSON.stringify(current), { status: 200 });
    });
    wrap(<JobStartRow domain="finance_accounting" object="payment_in_transit" />);
    expect(await screen.findByText("Orchestrator (Control-M) invokes it")).toBeTruthy();
    expect(screen.getByText("Default")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change start" }));
    fireEvent.change(screen.getByLabelText("How this job starts"), { target: { value: "file_arrival" } });
    fireEvent.click(screen.getByRole("button", { name: /Save/ }));
    expect(await screen.findByText("Own setting")).toBeTruthy();
    expect(screen.getByText("A new landing file starts it")).toBeTruthy();
    expect(puts[0]).toEqual({ url: "/api/objects/finance_accounting/payment_in_transit/job-start", body: { start: "file_arrival" } });
  });

  it("sets the clock of the datalake step and names the live marts to publish again", async () => {
    const puts: unknown[] = [];
    let current: JobStart = { ...byDefault, datalake_waits: null, live_marts: ["transit_live"] };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "PUT") {
        puts.push(JSON.parse(String(init.body)));
        current = { ...current, datalake_every: 30 };
      }
      return new Response(JSON.stringify(current), { status: 200 });
    });
    wrap(<JobStartRow domain="finance_accounting" object="payment_in_transit" />);
    expect(await screen.findByText("Right after staging")).toBeTruthy();
    expect(screen.queryByText(/wait in staging/)).toBeNull();
    expect(screen.getByText(/These live marts read this object: transit_live/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change start" }));
    fireEvent.change(screen.getByLabelText("When the datalake step runs"), { target: { value: "30" } });
    expect(screen.getByText(/wait in staging/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Save/ }));
    expect(await screen.findByRole("button", { name: "Change start" })).toBeTruthy();
    expect(screen.getByText("Every 30 minutes")).toBeTruthy();
    expect(screen.getByText("Own setting")).toBeTruthy(); // of the datalake step: the start is still the default
    expect(screen.getAllByText("Default")).toHaveLength(1);
    expect(puts).toEqual([{ start: "orchestrator", datalake_every: 30 }]);
  });

  it("has no clock for an object whose rows cannot wait", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(byDefault), { status: 200 }));
    wrap(<JobStartRow domain="finance_accounting" object="eft_return" />);
    fireEvent.click(await screen.findByRole("button", { name: "Change start" }));
    expect(screen.queryByLabelText("When the datalake step runs")).toBeNull();
    expect(screen.queryByText("Datalake step")).toBeNull();
  });

  it("is hidden for objects whose job reads no landing files", async () => {
    const fetched = vi.spyOn(globalThis, "fetch").mockImplementation(
      async () => new Response(JSON.stringify({ ...byDefault, applies: false }), { status: 200 }),
    );
    const { container } = wrap(<JobStartRow domain="finance_accounting" object="paninfo" />);
    await vi.waitFor(() => expect(fetched).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 10));
    expect(container.querySelector('[aria-label="Lambda start"]')).toBeNull();
  });
});
