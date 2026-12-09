// The AppFlow block of a Salesforce source in the spec editor (D111).
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { AppFlowOptions, ObjectSpec } from "../api";
import { AppFlowFields } from "./SpecEditor";

afterEach(cleanup);

function setup(options: AppFlowOptions, errors: { loc: string[]; msg: string }[] = []) {
  const patches: Partial<ObjectSpec["source"]>[] = [];
  const view = render(
    <AppFlowFields options={options} flowName={null} columns={["id", "stage_name", "amount"]} errors={errors} onChange={(p) => patches.push(p)} />,
  );
  return { patches, view };
}

describe("AppFlowFields", () => {
  it("switches a scheduled flow to on demand and drops the schedule", () => {
    const { patches } = setup({ flow: "generated", trigger: "scheduled", schedule: "rate(1days)" });
    expect((screen.getByLabelText("Schedule") as HTMLInputElement).value).toBe("rate(1days)");
    fireEvent.change(screen.getByLabelText("Runs"), { target: { value: "on_demand" } });
    expect(patches[0].appflow).toMatchObject({ trigger: "on_demand", schedule: null });
  });

  it("adds a filter, and between asks for an upper bound", () => {
    const { patches, view } = setup({ flow: "generated", schedule: "rate(1days)" });
    fireEvent.click(screen.getByRole("button", { name: /Add filter/ }));
    expect(patches[0].appflow?.filters).toEqual([{ column: "id", operator: "equal_to", value: "" }]);
    view.rerender(
      <AppFlowFields
        options={{ schedule: "rate(1days)", filters: [{ column: "amount", operator: "equal_to", value: "1" }] }}
        flowName={null}
        columns={["id", "amount"]}
        errors={[{ loc: ["source", "salesforce", "appflow", "filters", "0"], msg: "value must be a number" }]}
        onChange={(p) => patches.push(p)}
      />,
    );
    expect(screen.getByText("value must be a number")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Filter 1 operator"), { target: { value: "between" } });
    expect(patches[1].appflow?.filters?.[0]).toMatchObject({ operator: "between", value_to: "" });
  });

  it("an existing flow asks for its name and landing prefix only", () => {
    setup({ flow: "existing" });
    expect(screen.getByText("Flow name")).toBeTruthy();
    expect(screen.getByText("Landing prefix")).toBeTruthy();
    expect(screen.queryByLabelText("Runs")).toBeNull();
    expect(screen.queryByRole("button", { name: /Add filter/ })).toBeNull();
  });

  it("edits the start offset, failure limit, initial flow date and description", () => {
    const { patches } = setup({ flow: "generated", schedule: "rate(1days)" });
    fireEvent.change(screen.getByLabelText("Start offset"), { target: { value: "15" } });
    fireEvent.change(screen.getByLabelText("Deactivate after failures"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("Initial flow from"), { target: { value: "2025-01-01" } });
    fireEvent.change(screen.getByLabelText("Flow description"), { target: { value: "Opportunity copy" } });
    expect(patches.map((p) => p.appflow)).toMatchObject([
      { schedule_offset_minutes: 15 }, { deactivate_after_failures: 3 }, { initial_from: "2025-01-01" }, { description: "Opportunity copy" },
    ]);
  });
});
