// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { api } from "../api";
import { SpecEditor } from "./SpecEditor";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("SpecEditor opened from a missing-columns flag (D106)", () => {
  it("explains the refusal and links to the Schema changes tab instead of a blank error page", async () => {
    vi.spyOn(api, "object").mockResolvedValue({ spec: null, yaml: "" } as never);
    const start = vi.spyOn(api, "startDraft").mockRejectedValue(
      new Error("409: batch_101.csv has no new columns, only missing ones (Acquirer Reference), so there is nothing to add to the spec."),
    );
    render(<SpecEditor domain="d" object="o" event="b1" />);
    await waitFor(() => expect(screen.getByText("No draft for this schema change")).toBeTruthy());
    expect(screen.getByText(/has no new columns, only missing ones/).textContent).not.toMatch(/^409/);
    expect(screen.getByRole("link", { name: /Go to Schema changes/ }).getAttribute("href")).toBe("#/objects/d/o/alerts");
    expect(screen.getByRole("link", { name: /Edit the spec/ }).getAttribute("href")).toBe("#/objects/d/o/edit");
    expect(start).toHaveBeenCalledOnce(); // no draft is made behind the person's back
  });
});
