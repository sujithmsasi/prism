// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { api, type Run, type SchemaEvent } from "../api";
import { NoChangeNotice } from "../editor/SpecEditor";
import { EventActions } from "../pages/ObjectPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const event = (over: Partial<SchemaEvent> = {}): SchemaEvent => ({
  object: "o", file: "batch_104.csv", batch_id: "b1", time: "", added: [], missing: ["Interchange (NC)"],
  decision: "pending", policy: "stop_and_flag",
  actions: { review: false, load_with_blanks: true, dismiss: true }, actions_note: "", ...over,
});

describe("EventActions (D106)", () => {
  it("offers Load with blanks and Dismiss, not an empty Review, for a file that only lacks columns", async () => {
    const load = vi.spyOn(api, "loadWithBlanks").mockResolvedValue({ status: "succeeded", message: "" } as Run);
    render(<EventActions event={event()} domain="d" object="o" />);
    expect(screen.queryByRole("link", { name: /Review/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Load with blanks/ }));
    await waitFor(() => expect(load).toHaveBeenCalledWith("d", "o", "b1"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("dismisses a flag", async () => {
    const dismiss = vi.spyOn(api, "dismissSchemaEvent").mockResolvedValue(event({ decision: "dismissed" }));
    render(<EventActions event={event({ actions: { review: false, load_with_blanks: false, dismiss: true } })} domain="d" object="o" />);
    expect(screen.queryByRole("button", { name: /Load with blanks/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(dismiss).toHaveBeenCalledWith("d", "o", "b1"));
  });

  it("shows why a load with blanks did not finish", async () => {
    vi.spyOn(api, "loadWithBlanks").mockResolvedValue({ status: "stopped_tests_failed", message: "staging tests failed" } as Run);
    render(<EventActions event={event()} domain="d" object="o" />);
    fireEvent.click(screen.getByRole("button", { name: /Load with blanks/ }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("staging tests failed"));
  });

  it("wraps a long message on its own line instead of widening the row", async () => {
    const long = "same file content already loaded in batch fin_adyen_settlement_detail_20261205T004938120181Z_5291c986";
    vi.spyOn(api, "loadWithBlanks").mockRejectedValue(new Error(`409: ${long}`));
    const { container } = render(<EventActions event={event()} domain="d" object="o" />);
    fireEvent.click(screen.getByRole("button", { name: /Load with blanks/ }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(long);
    expect(alert.className).toContain("max-w-60");
    expect(alert.className).toContain("whitespace-normal");
    expect(alert.className).toContain("[overflow-wrap:anywhere]");
    expect(alert.parentElement).toBe(container.firstChild); // below the buttons, not beside them
  });

  it("keeps Review for new columns", () => {
    render(
      <EventActions
        event={event({ added: ["Acquirer Reference"], missing: [], actions: { review: true, load_with_blanks: false, dismiss: true } })}
        domain="d" object="o"
      />,
    );
    expect(screen.getByRole("link", { name: /Review/ }).getAttribute("href")).toContain("b1");
  });

  it("offers nothing once a flag is decided", () => {
    render(<EventActions event={event({ decision: "loaded_with_blanks", actions: { review: false, load_with_blanks: false, dismiss: false } })} domain="d" object="o" />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("NoChangeNotice (D106)", () => {
  it("explains a draft started from a file that only lacks columns and offers Discard", () => {
    const onDiscard = vi.fn();
    render(<NoChangeNotice version={2} event={event({ missing: ["Acquirer Reference"] })} busy={false} onDiscard={onDiscard} eventsHref="#/x" />);
    expect(screen.getByText("Nothing to change for batch_104.csv")).toBeTruthy();
    expect(screen.getByText(/missing "Acquirer Reference" rather than adding columns/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Discard draft/ }));
    expect(onDiscard).toHaveBeenCalledOnce();
  });

  it("says an unchanged draft has nothing to approve", () => {
    render(<NoChangeNotice version={2} event={null} busy={false} onDiscard={() => {}} eventsHref="#/x" />);
    expect(screen.getByText("No changes from version 2")).toBeTruthy();
  });
});
