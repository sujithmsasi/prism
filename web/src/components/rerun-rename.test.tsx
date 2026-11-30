// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { api, type Run } from "../api";
import { RenameObject } from "./RenameObject";
import { RunResults } from "../pages/ObjectPage";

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
