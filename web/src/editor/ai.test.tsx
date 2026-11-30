// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { AiDraftPanel } from "./SpecEditor";
import { AiDraftChoice } from "../pages/OnboardWizard";
import type { AiDraftInfo } from "../api";

afterEach(cleanup);

const base: AiDraftInfo = { drafter: "ai", provider: "anthropic", model: "claude-opus-5-5", rationale: [], notice: null, tries: 1 };

describe("AiDraftPanel", () => {
  it("shows the model and the rationale for an AI draft", () => {
    render(<AiDraftPanel info={{ ...base, rationale: ["Payout Reference is unique.", "Amounts are decimals."] }} />);
    expect(screen.getByText(/Drafted with AI/)).toBeTruthy();
    expect(screen.getByText("anthropic · claude-opus-5-5")).toBeTruthy();
    expect(screen.getByText("Payout Reference is unique.")).toBeTruthy();
  });

  it("shows the fallback notice when the rule-based draft was used", () => {
    render(<AiDraftPanel info={{ ...base, drafter: "rules", notice: "AI draft unavailable: No API key." }} />);
    expect(screen.getByText(/AI draft not used/)).toBeTruthy();
    expect(screen.getByText("AI draft unavailable: No API key.")).toBeTruthy();
  });
});

describe("AiDraftChoice", () => {
  it("says why AI is not set up and that it falls back", () => {
    render(<AiDraftChoice status={{ provider: "anthropic", model: "claude-opus-5-5", available: false, reason: "No API key: set ANTHROPIC_API_KEY in .env and restart PRISM." }} />);
    expect(screen.getByText("AI drafting is not set up")).toBeTruthy();
    expect(screen.getByText(/set ANTHROPIC_API_KEY/)).toBeTruthy();
  });

  it("names the model when available", () => {
    render(<AiDraftChoice status={{ provider: "anthropic", model: "claude-opus-5-5", available: true, reason: null }} />);
    expect(screen.getByText("claude-opus-5-5")).toBeTruthy();
  });
});
