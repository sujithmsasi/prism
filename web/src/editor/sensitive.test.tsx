// @vitest-environment jsdom
// Sensitive-data guard (D154): labels in the spec editor, the scheme in Settings, and what the AI saw.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { api, type AiCall, type SensitiveScheme } from "../api";
import { GuardNote } from "../components/GuardNote";
import { AiDraftPanel, SensitivitySelect } from "./SpecEditor";
import { SensitiveDataSettingsPage } from "../pages/SensitiveDataSettings";
import { GuardBadge } from "../pages/AiUsePage";
import { crumbsFor } from "../App";
import { parseRoute } from "../router";
import { queryClient } from "../queries";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  queryClient.clear();
});

const scheme: SensitiveScheme = {
  source: "default",
  unlabelled: "internal",
  labels: [
    { label: "public", ai: "keep" },
    { label: "internal", ai: "keep" },
    { label: "confidential", ai: "mask" },
    { label: "restricted", ai: "hide" },
  ],
  names: { confidential: ["email", "phone"], restricted: ["iban", "card_number"] },
  values: { email: "confidential", card_number: "restricted" },
  problem: null,
};

describe("SensitivitySelect", () => {
  it("offers the scheme's labels and Not set, and says what the AI gets", () => {
    const onChange = vi.fn();
    render(<SensitivitySelect index={1} value="confidential" scheme={scheme} onChange={onChange} />);
    const select = screen.getByLabelText("Column 2 sensitivity") as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual(["", "public", "internal", "confidential", "restricted"]);
    expect(select.title).toBe("AI sees the format only");
    fireEvent.change(select, { target: { value: "" } });
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it("keeps a label the scheme does not know, and says so", () => {
    render(<SensitivitySelect index={0} value="top_secret" scheme={scheme} onChange={() => {}} />);
    expect(screen.getByText("top_secret (unknown)")).toBeTruthy();
    expect(screen.getByText(/treats it as the highest label/)).toBeTruthy();
  });
});

describe("what the AI saw", () => {
  it("names masked and hidden columns on the AI draft panel", () => {
    render(
      <AiDraftPanel
        info={{ drafter: "ai", provider: "anthropic", model: "m", rationale: [], notice: null, tries: 1, guard: { masked: ["Shopper Email"], hidden: ["Card"] } }}
      />,
    );
    expect(screen.getByText("AI saw only the format of: Shopper Email.")).toBeTruthy();
    expect(screen.getByText("AI did not see the values of: Card.")).toBeTruthy();
  });

  it("shows nothing when nothing was masked", () => {
    const { container } = render(<GuardNote report={{ masked: [], hidden: [] }} />);
    expect(container.textContent).toBe("");
  });

  it("marks an AI use call that was masked, with the columns on hover", () => {
    const call = { id: "c", status: "ok", masked_columns: ["shopper_email"], hidden_columns: ["iban"], replaced_values: 2 } as AiCall;
    render(<GuardBadge call={call} />);
    const badge = screen.getByText("Masked");
    expect(badge.getAttribute("title")).toContain("Format only: shopper_email");
    expect(badge.getAttribute("title")).toContain("Left out: iban");
    expect(badge.getAttribute("title")).toContain("2 email, card or IBAN values removed");
  });
});

describe("Settings > Sensitive data", () => {
  it("lists the labels, what the AI gets and the value checks", async () => {
    vi.spyOn(api, "sensitiveData").mockResolvedValue(scheme);
    render(<SensitiveDataSettingsPage />);
    await waitFor(() => expect(screen.getByLabelText("Sensitivity labels")).toBeTruthy());
    expect(screen.getByText("Sees the format only (AB-12 becomes XX-99)")).toBeTruthy();
    expect(screen.getByText("Does not see the values")).toBeTruthy();
    expect(screen.getByText("iban, card_number")).toBeTruthy();
    expect(screen.getByText(/Looks like a card number/)).toBeTruthy();
    expect(crumbsFor(parseRoute("#/settings/sensitive-data"), null).map((c) => c.label)).toEqual(["Settings", "Sensitive data"]);
  });

  it("says plainly when the scheme in config has a mistake", async () => {
    vi.spyOn(api, "sensitiveData").mockResolvedValue({ ...scheme, problem: "sensitive_data.labels: use keep, mask or hide (a: show)" });
    render(<SensitiveDataSettingsPage />);
    await waitFor(() => expect(screen.getByText(/has a mistake/)).toBeTruthy());
    expect(screen.getByText(/will not send table values to the AI/)).toBeTruthy();
  });
});
