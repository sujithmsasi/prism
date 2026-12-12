// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { LlmSettingsView, SettingField } from "../api";
import { changedValues, formFrom, lightSteps, sessionText, SettingsPage, sourceLabel } from "./SettingsPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const field = (value: string | null, source = "default", extra: Partial<SettingField> = {}): SettingField => ({
  value, effective: value, source, env_var: null, locked: source.startsWith("env:"), ...extra,
});

function view(provider: string): LlmSettingsView {
  return {
    editable: true,
    fields: {
      provider: field(provider, "settings.local.yaml"),
      model_id: field(provider === "bedrock" ? "anthropic.claude-opus-5-5" : "claude-opus-5-5", "config.example.yaml"),
      region: field("eu-west-2", "env:PRISM_LLM_REGION", { env_var: "PRISM_LLM_REGION" }),
      aws_profile: field(provider === "bedrock" ? "demo-sso" : null, provider === "bedrock" ? "settings.local.yaml" : "default"),
      effort: field("low", "config.example.yaml"),
      timeout_seconds: field(null),
      bedrock_api: field(null),
      light_model_id: { ...field(null), effective: provider === "bedrock" ? "anthropic.claude-haiku-5-5" : "claude-haiku-5-5" },
      light_steps: { ...field(null), effective: "suggest_check,review" },
    },
    defaults: {
      model_id: { anthropic: "claude-opus-5-5", bedrock: "anthropic.claude-opus-5-5" }, effort: "low", timeout_seconds: 120,
      light_model_id: { anthropic: "claude-haiku-5-5", bedrock: "anthropic.claude-haiku-5-5" }, light_steps: "suggest_check,review",
    },
    steps: [{ id: "spec", label: "Spec" }, { id: "suggest_check", label: "Suggested checks" }, { id: "review", label: "Review" }],
    options: { provider: ["anthropic", "bedrock"], effort: ["low", "medium", "high", "max"], bedrock_api: ["mantle", "invoke"], regions: ["eu-west-1"] },
    api_key: { env_var: "ANTHROPIC_API_KEY", set: true, last4: "WXYZ", source: ".env" },
    aws_profile_env: "PRISM_AWS_PROFILE",
    aws_cli: false,
    last_test: null,
    status: { state: "untested", provider, model: "m", profile: null, message: null },
  };
}

function mockApi(v: LlmSettingsView) {
  const profiles = {
    profiles: [
      {
        name: "demo-sso", kind: "sso", region: "eu-west-1", sso_session: "demo", sso_region: "eu-west-1", account: "••••••••3333",
        role_name: "DataEngineer", has_start_url: true, session: { state: "expired", expires_at: null, seconds_left: 0 },
      },
    ],
    aws_cli: false,
    install_url: "https://example.invalid/install",
  };
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const body = url.includes("aws-profiles") ? profiles : v;
    return new Response(JSON.stringify(body), { status: 200 });
  });
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("settings helpers", () => {
  it("label sources and only send changed, unlocked fields", () => {
    expect(sourceLabel(field("x"))).toBe("Default");
    expect(sourceLabel(field("x", "settings.local.yaml"))).toBe("Saved here");
    expect(sourceLabel(field("x", "env:PRISM_LLM_REGION"))).toBe("Environment variable PRISM_LLM_REGION");
    const v = view("anthropic");
    const form = { ...formFrom(v), effort: "high", region: "us-east-1", aws_profile: "" };
    expect(changedValues(v, form)).toEqual({ effort: "high" });
    expect(changedValues(v, { ...formFrom(v), model_id: "" })).toEqual({ model_id: null });
  });

  it("describes SSO sessions", () => {
    expect(sessionText({ state: "signed_in", expires_at: "", seconds_left: 6 * 3600 + 12 * 60 }).text).toBe("Signed in, expires in 6 h 12 min");
    expect(sessionText({ state: "expired", expires_at: "", seconds_left: 0 }).tone).toBe("bad");
    expect(sessionText(null).text).toBe("Not an SSO profile");
  });
});

describe("SettingsPage", () => {
  it("lets a person pick the steps that use the small model", async () => {
    mockApi(view("anthropic"));
    renderPage();
    const box = (await screen.findByLabelText("Small model for Spec")) as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect((screen.getByLabelText("Small model for Review") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Small model id") as HTMLInputElement).placeholder).toBe("claude-haiku-5-5");
    fireEvent.click(box);
    expect((screen.getByLabelText("Small model for Spec") as HTMLInputElement).checked).toBe(true);
    expect(lightSteps(view("anthropic"), { light_steps: "none" })).toEqual([]);
  });

  it("shows the masked API key only for anthropic, and env-locked fields as read-only", async () => {
    mockApi(view("anthropic"));
    renderPage();
    expect(await screen.findByText("Set, ends in …WXYZ")).toBeTruthy();
    expect(screen.getByLabelText("API key")).toBeTruthy();
    expect(screen.queryByLabelText("AWS profile")).toBeNull();
    expect(screen.queryByText("sk-ant-test")).toBeNull();
  });

  it("explains a key that comes from the computer's own environment, and offers Test connection beside it", async () => {
    const v = view("anthropic");
    v.api_key = { env_var: "ANTHROPIC_API_KEY", set: true, last4: "VwAA", source: "env:ANTHROPIC_API_KEY", file_last4: "1111" };
    mockApi(v);
    renderPage();
    const note = await screen.findByRole("note", { name: "Key from the system" });
    expect(note.textContent).toContain("the key ending …VwAA");
    expect(note.textContent).toContain("the key ending …1111, not used now");
    expect(note.textContent).toContain("Edit environment variables for your account");
    expect((screen.getByLabelText("API key") as HTMLInputElement).disabled).toBe(true);
    expect(screen.getAllByRole("button", { name: /Test connection/ }).length).toBeGreaterThan(1);
  });

  it("switching to Bedrock shows the profile, region lock and SSO status, and swaps the default model", async () => {
    mockApi(view("anthropic"));
    renderPage();
    await screen.findByText("Set, ends in …WXYZ");
    fireEvent.click(screen.getByRole("radio", { name: /Amazon Bedrock/ }));
    expect(screen.queryByLabelText("API key")).toBeNull();
    expect(screen.getByLabelText("AWS profile")).toBeTruthy();
    expect((screen.getByLabelText("Model id") as HTMLInputElement).value).toBe("anthropic.claude-opus-5-5");
    expect((screen.getByLabelText("Region") as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText("Set by PRISM_LLM_REGION; change or unset it there, then restart.")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: /demo-sso/ }));
    expect(await screen.findByText("Session expired: sign in again")).toBeTruthy();
    expect(screen.getByText("aws sso login --profile demo-sso")).toBeTruthy(); // the AWS CLI is missing: show the command
    expect(screen.getByText("••••••••3333")).toBeTruthy();
  });
});
