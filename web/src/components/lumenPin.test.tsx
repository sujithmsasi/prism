// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { LumenPin } from "../api";
import { LumenPinRow, lumenPinText } from "./DomainRepoPublish";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const follows: LumenPin = {
  default: "0.1.1", override: null, effective: "0.1.1", source: "domain", set_by: null, set_at: null,
  repo: "example-org/fin-aws", known: ["0.1.0", "0.1.1"],
};

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("LUMEN release per job (D96)", () => {
  it("says where the release comes from", () => {
    expect(lumenPinText(follows, false)).toBe("the domain's default, from the repository link");
    expect(lumenPinText({ ...follows, source: "job", override: "0.1.0", effective: "0.1.0" }, true)).toBe(
      "pinned for this run group; the domain's default is 0.1.1",
    );
  });

  it("pins an object's job to an older release and clears it again", async () => {
    const puts: { url: string; body: unknown }[] = [];
    let current = follows;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      if (init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        puts.push({ url: String(input), body });
        current = body.version
          ? { ...follows, override: body.version, effective: body.version, source: "job" }
          : follows;
      }
      return new Response(JSON.stringify(current), { status: 200 });
    });
    wrap(<LumenPinRow domain="finance_accounting" object="adyen_payouts" />);
    expect(await screen.findByText("Domain default")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText("LUMEN release for this job"), { target: { value: "0.1.0" } });
    fireEvent.click(screen.getByRole("button", { name: /Save/ }));
    expect(await screen.findByText("Own pin")).toBeTruthy();
    expect(puts[0]).toEqual({ url: "/api/objects/finance_accounting/adyen_payouts/lumen-pin", body: { version: "0.1.0" } });

    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText("LUMEN release for this job"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Save/ }));
    expect(await screen.findByText("Domain default")).toBeTruthy();
    expect(puts[1].body).toEqual({ version: null });
  });

  it("pins a run group to a release typed in", async () => {
    const puts: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      if (init?.method === "PUT") puts.push(`${input} ${init.body}`);
      return new Response(JSON.stringify(follows), { status: 200 });
    });
    wrap(<LumenPinRow domain="finance_accounting" group="adyen_ingestion" />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText("LUMEN release for this job"), { target: { value: "other" } });
    expect(screen.getByText(/Every member runs on the group's release/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Other LUMEN release"), { target: { value: "0.2.0" } });
    fireEvent.click(screen.getByRole("button", { name: /Save/ }));
    await vi.waitFor(() => expect(puts).toEqual(['/api/domains/finance_accounting/run-groups/adyen_ingestion/lumen-pin {"version":"0.2.0"}']));
  });
});
