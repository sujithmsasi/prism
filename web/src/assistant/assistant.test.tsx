// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { AssistantReply } from "../api";
import { parseRoute } from "../router";
import { AssistantPanel, transcript } from "./AssistantPanel";
import { contextLabel, routeContext } from "./context";
import { Markdown, parseBlocks } from "./markdown";

beforeEach(() => {
  sessionStorage.clear();
  window.location.hash = "";
  Element.prototype.scrollTo = vi.fn() as never;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

const reply: AssistantReply = {
  reply: "The last run stopped at **staging**:\n\n- `gross_currency` failed its pattern\n- 1 row",
  mode: "ai",
  notice: null,
  model: { provider: "anthropic", model: "claude-opus-5-5" },
  steps: [
    { tool: "list_runs", label: "Read runs", target: "fin/settlement", ok: true },
    { tool: "get_object", label: "Read the spec", target: "fin/settlement", ok: true },
  ],
  proposals: [
    {
      id: "p1",
      domain: "fin",
      object: "settlement",
      title: "Allow lower-case currency",
      reason: "Files send eur.",
      yaml: "spec_version: 1\n",
      diff: "--- a\n+++ b\n@@ -1 +1 @@\n-pattern: ^[A-Z]{3}$\n+pattern: ^[A-Za-z]{3}$",
      change: { kind: "compatible", breaking: [], compatible: ["pattern changed"] },
      confidence: { level: "low", reasons: ["The AI itself is not sure: other files may send mixed case."], needs_review: true },
      review: [
        { id: "key", label: "Key columns", text: "psp_reference. Check that these pick out exactly one row.", changed: false },
        { id: "sensitive", label: "Personal or card columns", text: "No column name looks personal.", changed: false },
      ],
    },
  ],
  links: [{ label: "Open runs", href: "#/objects/fin/settlement/runs" }],
};

describe("closed panel", () => {
  it("casts no shadow on the page edge while it is closed (D199)", () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => json({}, 404));
    const panel = (open: boolean) => <AssistantPanel context={{ page: "home" }} open={open} onClose={() => {}} />;
    wrap(panel(false));
    expect(screen.getByLabelText("PRISM assistant").className).not.toContain("shadow-2xl");
    cleanup();
    wrap(panel(true));
    expect(screen.getByLabelText("PRISM assistant").className).toContain("shadow-2xl");
  });
});

describe("page context", () => {
  it("sends only the route's names", () => {
    expect(routeContext(parseRoute("#/objects/fin/settlement/runs"))).toEqual({ page: "object", domain: "fin", object: "settlement", tab: "runs" });
    expect(routeContext(parseRoute("#/objects/fin/settlement/edit"))).toEqual({ page: "edit", domain: "fin", object: "settlement" });
    expect(routeContext(parseRoute("#/run-groups/fin/nightly/edit"))).toEqual({ page: "run-group", domain: "fin", group: "nightly" });
    expect(routeContext(parseRoute("#/settings/logging"))).toEqual({ page: "settings", section: "logging" });
    expect(routeContext(parseRoute("#/"))).toEqual({ page: "home" });
  });

  it("labels the context chip", () => {
    expect(contextLabel({ page: "object", domain: "fin", object: "settlement", tab: "runs" })).toBe("settlement · Runs");
    expect(contextLabel({ page: "edit", domain: "fin", object: "settlement" })).toBe("settlement · Edit spec");
    expect(contextLabel({ page: "domain", domain: "fin" })).toBe("fin");
    expect(contextLabel({ page: "models", domain: "fin" })).toBe("fin · Models");
    expect(contextLabel({ page: "home" })).toBe("All domains");
  });
});

describe("markdown", () => {
  it("parses paragraphs, lists and code fences", () => {
    const blocks = parseBlocks("Hello\nworld\n\n- a\n- b\n\n1. one\n\n```yaml\nkey: [id]\n```");
    expect(blocks.map((b) => b.kind)).toEqual(["p", "ul", "ol", "code"]);
    expect(blocks[0]).toEqual({ kind: "p", text: "Hello world" });
  });

  it("links only app routes and https, and never renders HTML", () => {
    const { container } = render(
      <Markdown text={"See [runs](#/objects/fin/x/runs), [docs](https://example.org) and [bad](javascript:alert(1)) <b>x</b>"} />,
    );
    const links = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(links).toEqual(["#/objects/fin/x/runs", "https://example.org"]);
    expect(container.querySelector("b")).toBeNull();
    expect(container.textContent).toContain("<b>x</b>");
  });
});

describe("transcript", () => {
  it("leaves out failed turns", () => {
    expect(
      transcript([
        { role: "user", content: "a" },
        { role: "assistant", content: "could not answer", error: true },
        { role: "user", content: "b" },
      ]),
    ).toEqual([{ role: "user", content: "a" }, { role: "user", content: "b" }]);
  });
});

describe("AssistantPanel", () => {
  function mockApi(chat = reply) {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.startsWith("/api/assistant/suggestions")) return json({ prompts: ["Why did the last run fail?"] });
      if (url === "/api/settings/llm/status") {
        return json({ state: "connected", provider: "anthropic", model: "claude-opus-5-5", profile: null, message: null });
      }
      if (url === "/api/assistant/chat") return json(chat);
      if (url === "/api/assistant/proposals/draft") return json({ id: "d1" });
      return json({}, 404);
    });
    return calls;
  }

  it("asks with the page context and shows the answer, steps, proposal and links", async () => {
    const calls = mockApi();
    wrap(<AssistantPanel open onClose={() => {}} context={{ page: "object", domain: "fin", object: "settlement", tab: "runs" }} />);
    expect(screen.getByText("settlement · Runs")).toBeTruthy();
    fireEvent.click(await screen.findByText("Why did the last run fail?"));
    await screen.findByText("Allow lower-case currency");
    const chat = calls.find((c) => c.url === "/api/assistant/chat");
    expect(chat?.body).toEqual({
      messages: [{ role: "user", content: "Why did the last run fail?" }],
      context: { page: "object", domain: "fin", object: "settlement", tab: "runs" },
    });
    expect(screen.getByText("staging").tagName).toBe("STRONG");
    expect(screen.getByText("Looked at 2 things")).toBeTruthy();
    expect(screen.getByText("+pattern: ^[A-Za-z]{3}$")).toBeTruthy();
    expect(screen.getByText(/proposed, not saved/)).toBeTruthy();
    expect(screen.getByText("Open runs").closest("a")?.getAttribute("href")).toBe("#/objects/fin/settlement/runs");
    expect(screen.getByText("Anthropic · claude-opus-5-5")).toBeTruthy();
  });

  it("saves a proposal as a draft only when the person presses the button, then opens the editor", async () => {
    const calls = mockApi();
    wrap(<AssistantPanel open onClose={() => {}} context={{ page: "home" }} />);
    const box = screen.getByLabelText("Message the assistant");
    fireEvent.change(box, { target: { value: "Fix the currency check" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await screen.findByText("Allow lower-case currency");
    expect(calls.some((c) => c.url === "/api/assistant/proposals/draft")).toBe(false);
    // how sure it is, and the check list: Save stays off until every item is ticked (D153)
    expect(screen.getByTestId("ai-confidence").textContent).toBe("Low confidence: check closely");
    expect(screen.getByText("Look at this change closely before you save it.")).toBeTruthy();
    const button = screen.getByText("Save as draft and review").closest("button") as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "Key columns" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Personal or card columns" }));
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    await waitFor(() => expect(window.location.hash).toBe("#/objects/fin/settlement/edit"));
    const save = calls.find((c) => c.url === "/api/assistant/proposals/draft");
    expect(save?.body).toEqual({ domain: "fin", object: "settlement", spec_yaml: "spec_version: 1\n", checked: ["key", "sensitive"] });
  });

  it("can leave out the page context, and keeps the chat for the session", async () => {
    const calls = mockApi({ ...reply, proposals: [], links: [], steps: [], reply: "Hi." });
    const view = wrap(<AssistantPanel open onClose={() => {}} context={{ page: "object", domain: "fin", object: "settlement" }} />);
    fireEvent.click(screen.getByLabelText("Leave out page context"));
    const box = screen.getByLabelText("Message the assistant");
    fireEvent.change(box, { target: { value: "hello" } });
    fireEvent.click(screen.getByLabelText("Send"));
    await screen.findByText("Hi.");
    expect(calls.find((c) => c.url === "/api/assistant/chat")?.body).toMatchObject({ context: { page: "home" } });
    view.unmount();
    wrap(<AssistantPanel open onClose={() => {}} context={{ page: "home" }} />);
    expect(screen.getByText("Hi.")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("New chat"));
    expect(screen.queryByText("Hi.")).toBeNull();
  });

  it("shows offline answers and errors plainly", async () => {
    mockApi({ ...reply, mode: "offline", notice: "No API key.", proposals: [], links: [], steps: [], reply: "The AI connection is not available." });
    wrap(<AssistantPanel open onClose={() => {}} context={{ page: "home" }} />);
    const box = screen.getByLabelText("Message the assistant");
    fireEvent.change(box, { target: { value: "help" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByText("AI offline · answering from the docs")).toBeTruthy();
  });
});
