// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApiError, requestIdOf, type AppLogLine, type LoggingView } from "../api";
import { parseRoute, href } from "../router";
import { LoggingSettingsPage, LogsPage, levelTone, mergeLines } from "./LogsPage";
import { crumbsFor } from "../App";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

const line = (seq: number, over: Partial<AppLogLine> = {}): AppLogLine => ({
  seq, time: "2026-12-05T01:02:03.456+00:00", level: "INFO", logger: "prism.http", request_id: null,
  message: `line ${seq}`, exc: null, ...over,
});

describe("helpers", () => {
  it("merge new lines, drop repeats, cap, and replace on a server restart", () => {
    expect(mergeLines([line(1)], [line(1), line(2)], false).map((l) => l.seq)).toEqual([1, 2]);
    expect(mergeLines([line(1), line(2)], [line(3)], false, 2).map((l) => l.seq)).toEqual([2, 3]);
    expect(mergeLines([line(5)], [line(1)], true).map((l) => l.seq)).toEqual([1]);
    expect(levelTone("ERROR")).toBe("bad");
    expect(levelTone("DEBUG")).toBe("muted");
  });

  it("routes and links to the logs page", () => {
    expect(parseRoute("#/logs?level=ERROR&request=abc")).toEqual({ page: "logs", level: "ERROR", request: "abc", q: null });
    expect(href.logs({ request: "abc" })).toBe("#/logs?request=abc");
    expect(href.logs()).toBe("#/logs");
    expect(crumbsFor({ page: "logs", level: null, request: null, q: null }, null)).toEqual([{ label: "App logs" }]);
    expect(crumbsFor({ page: "settings", section: "logging" }, null)[1]).toEqual({ label: "Logging" });
  });

  it("keeps the request id of a failed call", () => {
    expect(requestIdOf(new ApiError(409, "nope", "r1"))).toBe("r1");
    expect(new ApiError(409, "nope", "r1").message).toBe("409: nope");
    expect(requestIdOf(new Error("x"))).toBeNull();
  });
});

describe("LogsPage", () => {
  it("tails the log, shows tracebacks and filters by request", async () => {
    const urls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      urls.push(url);
      const lines = url.includes("after=") ? [] : [
        line(1, { message: "GET /api/domains -> 200 in 3 ms", request_id: "req1" }),
        line(2, { level: "ERROR", logger: "prism.publish", message: "Publish failed", exc: "Traceback (most recent call last):\n  GitHubError" }),
      ];
      return new Response(JSON.stringify({ lines, next: 2, reset: false, active: true, server_level: "INFO" }), { status: 200 });
    });
    wrap(<LogsPage level={null} request={null} q={null} />);
    expect(await screen.findByText("Publish failed")).toBeTruthy();
    expect(screen.getByText(/GitHubError/)).toBeTruthy();
    expect(screen.getByText("2 lines, 1 error")).toBeTruthy();
    expect(urls[0]).toContain("level=INFO");
    fireEvent.click(screen.getByText("[req1]"));
    await waitFor(() => expect(urls.some((u) => u.includes("request_id=req1"))).toBe(true));
  });

  it("says when the server records less than the filter asks for", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      async () => new Response(JSON.stringify({ lines: [], next: 0, reset: false, active: true, server_level: "WARNING" }), { status: 200 }),
    );
    wrap(<LogsPage level="DEBUG" request={null} q={null} />);
    expect(await screen.findByText("The server is not recording debug lines")).toBeTruthy();
  });
});

describe("LoggingSettingsPage", () => {
  const view: LoggingView = {
    level: "INFO", source: "config.yaml", locked: false, env_var: "PRISM_LOG_LEVEL", levels: ["DEBUG", "INFO", "WARNING", "ERROR"],
    file: "logs/prism.log", files: ["prism.log"], max_mb: 10, backups: 5, active: true,
  };

  it("saves a new level", async () => {
    const bodies: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "PUT") {
        bodies.push(String(init.body));
        return new Response(JSON.stringify({ ...view, level: "DEBUG", source: "settings.local.yaml" }), { status: 200 });
      }
      return new Response(JSON.stringify(view), { status: 200 });
    });
    wrap(<LoggingSettingsPage />);
    expect(await screen.findByText("logs/prism.log")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Log level"), { target: { value: "DEBUG" } });
    fireEvent.click(screen.getByRole("button", { name: "Save level" }));
    expect(await screen.findByText("The server now records Debug and above.")).toBeTruthy();
    expect(JSON.parse(bodies[0])).toEqual({ level: "DEBUG" });
  });

  it("is locked when the env var sets the level", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      async () => new Response(JSON.stringify({ ...view, locked: true, level: "WARNING", source: "env:PRISM_LOG_LEVEL" }), { status: 200 }),
    );
    wrap(<LoggingSettingsPage />);
    expect(await screen.findByText("Set by PRISM_LOG_LEVEL")).toBeTruthy();
    expect((screen.getByLabelText("Log level") as HTMLSelectElement).disabled).toBe(true);
  });
});

describe("browser error reporting", () => {
  it("sends a script error to the app log once a minute per message", async () => {
    const { installErrorReporting } = await import("../lib/errorReport");
    const posted: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      if (init?.method === "POST") posted.push(`${String(input)} ${String(init.body)}`);
      return new Response(JSON.stringify({ logged: true }), { status: 200 });
    });
    installErrorReporting(window);
    window.dispatchEvent(new ErrorEvent("error", { message: "TypeError: boom", error: new TypeError("boom") }));
    window.dispatchEvent(new ErrorEvent("error", { message: "TypeError: boom", error: new TypeError("boom") }));
    await waitFor(() => expect(posted.length).toBe(1));
    expect(posted[0]).toContain("/api/logs/client");
    expect(posted[0]).toContain("TypeError: boom");
  });
});
