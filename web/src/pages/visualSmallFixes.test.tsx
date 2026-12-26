// Small fixes of the model designer (D228): short names, the first step of the Steps tab, and a new short name that
// core carries into the SQL or the steps of a model.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { aliasFor, toSteps } from "./modelEdit";
import { CARD, TXN, draft, openVisual } from "./visualTestKit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("the short name of an input", () => {
  it("is the whole name when the name is one word, and the first letters when it has more", () => {
    expect(aliasFor("onetimetransaction", [])).toBe("onetimetransaction");
    expect(aliasFor("currency", ["currency"])).toBe("currency2");
    expect(aliasFor("order", [])).toBe("order2"); // a word of SQL cannot be a short name
    expect(aliasFor("gl_journal_line", [])).toBe("gjl");
    expect(aliasFor("2fa", [])).toBe("t2fa");
  });
});

describe("the Steps tab of a model with no build (A13)", () => {
  it("starts with no step: there is nothing to turn into a first step", () => {
    const s = toSteps(draft());
    expect(s.build.mode).toBe("steps");
    expect(s.build.steps).toEqual([]);
    expect(s.build.output ?? null).toBeNull();
  });

  it("still makes the SQL of a model the first step", () => {
    const s = toSteps({ ...draft(), build: { mode: "sql", sql: "SELECT * FROM txn", mapping: null } });
    expect(s.build.steps).toEqual([{ name: "result", type: "sql", sql: "SELECT * FROM txn" }]);
  });

  it("shows the choice of a step, and no step of SQL", async () => {
    await openVisual([TXN, CARD]);
    fireEvent.mouseDown(screen.getByRole("tab", { name: /Steps/ }));
    fireEvent.click(screen.getByRole("button", { name: /Start a multi-step build/ }));
    const steps = screen.getByRole("list", { name: "Steps" });
    expect(within(steps).queryAllByRole("listitem")).toHaveLength(0);
    expect(screen.getByText("No step yet. Choose the kind of the first step, and add it.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Step type to add"), { target: { value: "join" } });
    fireEvent.click(screen.getByRole("button", { name: /Add step/ }));
    expect(within(steps).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.queryByText(/No step yet/)).toBeNull();
  });
});

describe("a new short name in a model written in SQL (A12)", () => {
  const rename = "POST /api/domains/d/models/rename-input";
  const type = (sql: string) => {
    fireEvent.mouseDown(screen.getByRole("tab", { name: /SQL/ }));
    fireEvent.change(screen.getByLabelText("Model SQL"), { target: { value: sql } });
  };
  const call = (fetched: { mock: { calls: unknown[][] } }) => fetched.mock.calls.find(([url]) => String(url).endsWith("/models/rename-input"));

  it("is carried into the SQL by core", async () => {
    const { next, fetched } = await openVisual([TXN, CARD], { [rename]: { build: { mode: "sql", sql: "SELECT pay.pan_id FROM pay" }, notes: [] } });
    type("SELECT txn.pan_id FROM txn");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    const alias = screen.getByLabelText("Alias of txn");
    fireEvent.change(alias, { target: { value: "pay" } });
    fireEvent.blur(alias);
    await waitFor(() => expect(call(fetched)).toBeTruthy());
    expect(JSON.parse(String((call(fetched)![1] as RequestInit).body))).toEqual({ build: { mode: "sql", sql: "SELECT txn.pan_id FROM txn", mapping: null }, old: "txn", new: "pay" });
    expect((await screen.findByRole("status")).textContent).toBe("The SQL of the model now reads pay where it read txn.");
    next();
    expect((screen.getByLabelText("Model SQL") as HTMLTextAreaElement).value).toBe("SELECT pay.pan_id FROM pay");
  });

  it("says what core could not change", async () => {
    const note = "The SQL gives the name txn to a part of its own, so it was not changed. Check the SQL.";
    const { fetched } = await openVisual([TXN, CARD], { [rename]: { build: { mode: "sql", sql: "WITH txn AS (SELECT 1) SELECT * FROM txn" }, notes: [note] } });
    type("WITH txn AS (SELECT 1) SELECT * FROM txn");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    const alias = screen.getByLabelText("Alias of txn");
    fireEvent.change(alias, { target: { value: "pay" } });
    fireEvent.blur(alias);
    await waitFor(() => expect(call(fetched)).toBeTruthy());
    expect((await screen.findByRole("status")).textContent).toBe(note);
  });

  it("is not asked of core for a visual mapping, which the page changes itself", async () => {
    const { fetched } = await openVisual([TXN, CARD]);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    const alias = screen.getByLabelText("Alias of txn");
    fireEvent.change(alias, { target: { value: "pay" } });
    fireEvent.blur(alias);
    expect(call(fetched)).toBeUndefined();
  });
});
