// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import type { LumenReleases } from "../api";
import { compareReleases, newerRelease } from "../components/LumenRelease";
import { newLink, type RepoLink, RepoLinksEditor } from "../components/RepoLinksEditor";
import { queryClient } from "../queries";
import { LumenReleasesPage } from "./LumenReleasesSettings";

const release = (version: string, over = {}) => ({
  version, status: "supported" as const, released_at: "2027-01-05T10:00:00Z", summary: `Notes of ${version}`,
  changes: [{ kind: "added", text: `New in ${version}` }], breaking: false, ...over,
});
const view: LumenReleases = {
  editable: true, location: "", looking: false, from: null, kind: "built_in", checked_at: null, error: null, latest: "0.3.0",
  releases: [release("0.3.0"), release("0.2.3")], behind: [],
};
const found: LumenReleases = {
  ...view, location: "example-org/lumen", from: "example-org/lumen", kind: "github", checked_at: new Date().toISOString(), latest: "0.10.0",
  releases: [release("0.11.0", { status: "yanked" }), release("0.10.0"), ...view.releases],
  behind: [{ domain: "finance_accounting", link: "default", version: "0.3.0" }],
};

let calls: string[] = [];
beforeEach(() => {
  calls = [];
  queryClient.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    calls.push(`${init?.method ?? "GET"} ${input} ${init?.body ?? ""}`.trim());
    return new Response(JSON.stringify(init?.method ? found : view), { status: 200 });
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const page = () => render(<QueryClientProvider client={queryClient}><LumenReleasesPage /></QueryClientProvider>);

describe("LUMEN releases (D186)", () => {
  it("compares release numbers as numbers", () => {
    expect(compareReleases("0.10.0", "0.9.0")).toBeGreaterThan(0);
    expect(newerRelease("0.9.0", "0.10.0")).toBe("0.10.0");
    expect(newerRelease("0.10.0", "0.10.0")).toBeNull();
    expect(newerRelease("0.11.0", "0.10.0")).toBeNull();
    expect(newerRelease("0.9.0", null)).toBeNull();
  });

  it("saves the place, then shows the latest release and who uses an older one", async () => {
    page();
    expect(await screen.findByText(/This list came with PRISM/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Look now/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Where LUMEN is published"), { target: { value: "example-org/lumen" } });
    fireEvent.click(screen.getByRole("button", { name: /Save/ }));
    expect(await screen.findByText("LUMEN 0.10.0 is the latest release")).toBeTruthy();
    expect(calls).toContain('PUT /api/settings/lumen-releases {"values":{"location":"example-org/lumen"}}');
    expect(screen.getByLabelText("Domains on an older release").textContent).toContain("finance_accounting uses 0.3.0");
    expect(screen.getByText("Withdrawn")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Look now/ }));
    await waitFor(() => expect(calls).toContain("POST /api/settings/lumen-releases/look"));
  });

  it("keeps the list and says why when the place cannot be read", async () => {
    queryClient.setQueryData(["settings", "lumen-releases"], { ...found, error: "Could not reach GitHub" });
    page();
    expect(await screen.findByText(/Could not reach GitHub\. The list below is the last one PRISM has/)).toBeTruthy();
    expect(screen.getByLabelText("LUMEN releases").textContent).toContain("0.10.0");
  });

  it("offers the latest on a repository link, and changes it only on a press", async () => {
    queryClient.setQueryData(["settings", "lumen-releases"], found);
    let links: RepoLink[] = [{ ...newLink([]), repo: "example-org/fin-aws", lumen_version: "0.3.0" }];
    const onChange = vi.fn((next: RepoLink[]) => (links = next));
    render(<RepoLinksEditor links={links} systems={[]} onChange={onChange} />);
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: "Use 0.10.0, the latest" }));
    expect(links[0].lumen_version).toBe("0.10.0");
    fireEvent.click(screen.getByRole("button", { name: /Link a repository/ }));
    expect(links[1].lumen_version).toBe("0.10.0"); // a new link starts on the latest
  });
});
