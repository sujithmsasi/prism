// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { api, type Run } from "../api";
import { RenameObject } from "./RenameObject";
import { DataTab, RunResults } from "../pages/ObjectPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const wrap = (node: ReactNode) =>
  render(<QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>);

const run = (status: string, message = ""): Run => ({
  batch_id: `b_${status}`, file: "f.csv", status, message, started: "", finished: "", rows: {}, checks: [],
  schema_change: null,
});

describe("RunResults", () => {
  it("offers Reprocess when a file was skipped as already loaded", () => {
    const onReprocess = vi.fn();
    render(<RunResults results={[run("skipped_already_loaded", "already loaded")]} onReprocess={onReprocess} />);
    fireEvent.click(screen.getByRole("button", { name: /Reprocess/ }));
    expect(onReprocess).toHaveBeenCalledOnce();
  });

  it("shows no Reprocess button when every file ran", () => {
    render(<RunResults results={[run("succeeded")]} onReprocess={() => {}} />);
    expect(screen.queryByRole("button", { name: /Reprocess/ })).toBeNull();
  });
});

describe("RenameObject", () => {
  it("explains why a repo object cannot be renamed", () => {
    wrap(
      <RenameObject domain="d" object="o" check={{ allowed: false, reason: "Rename it in a pull request." }}
        onCancel={() => {}} onRenamed={() => {}} />,
    );
    expect(screen.getByText("Rename it in a pull request.")).toBeTruthy();
    expect(screen.queryByLabelText("New object name")).toBeNull();
  });

  it("checks snake_case and calls the API with the new name", async () => {
    const spy = vi.spyOn(api, "renameObject").mockResolvedValue({ domain: "d", old: "old_name", object: "new_name", tables_renamed: [] });
    const onRenamed = vi.fn();
    wrap(<RenameObject domain="d" object="old_name" check={{ allowed: true, reason: null }} onCancel={() => {}} onRenamed={onRenamed} />);
    const input = screen.getByLabelText("New object name");
    const button = screen.getByRole("button", { name: "Rename" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true); // unchanged name
    fireEvent.change(input, { target: { value: "Bad Name" } });
    expect(screen.getByText(/Use snake_case/)).toBeTruthy();
    fireEvent.change(input, { target: { value: "new_name" } });
    fireEvent.click(button);
    await waitFor(() => expect(onRenamed).toHaveBeenCalledWith("new_name"));
    expect(spy).toHaveBeenCalledWith("d", "old_name", "new_name");
  });
});

describe("DataTab", () => {
  it("shows staging and the datalake only, opening on the datalake", async () => {
    const data = vi.spyOn(api, "data").mockResolvedValue({
      layer: "datalake", table: "datalake.fin_fin_payment_in_transit", total: 1,
      columns: ["payment_id", "latest_row_indicator"], rows: [{ payment_id: 1, latest_row_indicator: "Y" }],
    } as never);
    wrap(<DataTab domain="d" object="o" />);
    expect(screen.getByRole("button", { name: "Staging" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Datalake" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Base" })).toBeNull();
    await waitFor(() => expect(screen.getByText("datalake.fin_fin_payment_in_transit")).toBeTruthy());
    expect(data).toHaveBeenCalledWith("d", "o", "datalake", "local");
  });

  it("switches to the tables the Spark engine wrote when Spark can run (D64)", async () => {
    vi.spyOn(api, "engines").mockResolvedValue([
      { value: "local", label: "Local", available: true, reason: "", default: true },
      { value: "spark", label: "Spark", available: true, reason: "", default: false },
    ]);
    const data = vi.spyOn(api, "data").mockResolvedValue({
      layer: "datalake", table: "datalake.t", total: 0, columns: [], rows: [],
    } as never);
    wrap(<DataTab domain="d" object="o" />);
    fireEvent.click(await screen.findByRole("button", { name: "Spark tables" }));
    await waitFor(() => expect(data).toHaveBeenCalledWith("d", "o", "datalake", "spark"));
  });

  it("counts the rows in the table list for the layer and engine on screen", async () => {
    vi.spyOn(api, "engines").mockResolvedValue([
      { value: "local", label: "Local", available: true, reason: "", default: true },
      { value: "spark", label: "Spark", available: true, reason: "", default: false },
    ]);
    vi.spyOn(api, "data").mockResolvedValue({ layer: "datalake", table: "datalake.t", total: 0, columns: [], rows: [] } as never);
    const counts = vi.spyOn(api, "rowCounts").mockImplementation(async (_d, _o, layer, engine) => {
      if (layer === "staging") throw new Error("500 no answer");
      return { layer, engine: engine ?? "local", rows: engine === "spark" ? { o: 1300, o_phone: 430 } : { o: 0, o_phone: 0 } };
    });
    const child = { name: "phone", object: "o_phone", path: "$.phones", description: "", key: ["uri"], column_count: 3, table_name: "t_o_phone", datalake_rows: 0 };
    wrap(<DataTab domain="d" object="o" childTables={[child]} />);
    expect(await screen.findByRole("option", { name: "o_phone (0 rows)" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Spark tables" }));
    expect(await screen.findByRole("option", { name: "o_phone (430 rows)" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "o (1,300 rows)" })).toBeTruthy();
    expect(counts).toHaveBeenCalledWith("d", "o", "datalake", "spark");
    // No count is better than a wrong one: while it loads, or when it cannot be read, only the name shows.
    fireEvent.click(screen.getByRole("button", { name: "Staging" }));
    expect(await screen.findByRole("option", { name: "o_phone" })).toBeTruthy();
  });

  it("hides the engine switch when Spark cannot run", async () => {
    const engines = vi.spyOn(api, "engines").mockResolvedValue([
      { value: "local", label: "Local", available: true, reason: "", default: true },
      { value: "spark", label: "Spark", available: false, reason: "Java not found", default: false },
    ]);
    vi.spyOn(api, "data").mockResolvedValue({ layer: "datalake", table: "datalake.t", total: 0, columns: [], rows: [] } as never);
    wrap(<DataTab domain="d" object="o" />);
    await waitFor(() => expect(engines).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Spark tables" })).toBeNull();
  });
});

describe("api.runNow", () => {
  it("sends the business date only when one is picked", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify({ results: [], summary: {} }), {
      status: 200, headers: { "Content-Type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetchMock);
    await api.runNow("d", "o", "qlik_initial", false, "2026-11-29");
    await api.runNow("d", "o", null);
    const bodies = fetchMock.mock.calls.map((c) => JSON.parse((c[1] as RequestInit).body as string));
    expect(bodies[0]).toEqual({ sample: "qlik_initial", force: false, business_date: "2026-11-29" });
    expect(bodies[1]).toEqual({ sample: null, force: false });
    await api.runNow("d", "o", null, false, null, "spark");
    expect(JSON.parse((fetchMock.mock.calls[2][1] as RequestInit).body as string)).toEqual({
      sample: null, force: false, engine: "spark",
    });
    vi.unstubAllGlobals();
  });
});
