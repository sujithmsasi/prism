// @vitest-environment jsdom
// The time zone of a time column is set in the form, not only in YAML (D220).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { Column, ObjectSpec } from "@/api";
import { TimeZoneSelect, UnusedTimeZone } from "./TimeZone";

const column = (name: string, type = "string"): Column => ({ name, source: name, type, required: false, pattern: null, time_zone_from: null, description: null });
const COLUMNS = [column("booked_at", "timestamp"), column("time_zone"), column("amount", "decimal(18,2)")];

afterEach(cleanup);

describe("TimeZoneSelect", () => {
  it("offers UTC and the text columns, and gives the chosen one", () => {
    const onChange = vi.fn();
    render(<TimeZoneSelect column={COLUMNS[0]} columns={COLUMNS} label="Column 1 time zone" onChange={onChange} />);
    const select = screen.getByLabelText("Column 1 time zone") as HTMLSelectElement;
    expect([...select.options].map((o) => o.text)).toEqual(["Times are in UTC", "Time zone from time_zone"]);
    fireEvent.change(select, { target: { value: "time_zone" } });
    expect(onChange).toHaveBeenCalledWith("time_zone");
  });

  it("goes back to UTC", () => {
    const onChange = vi.fn();
    render(<TimeZoneSelect column={{ ...COLUMNS[0], time_zone_from: "time_zone" }} columns={COLUMNS} label="zone" onChange={onChange} />);
    fireEvent.change(screen.getByLabelText("zone"), { target: { value: "" } });
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it("shows a chosen column that is no longer text", () => {
    const columns = [{ ...COLUMNS[0], time_zone_from: "amount" }, ...COLUMNS.slice(1)];
    render(<TimeZoneSelect column={columns[0]} columns={columns} label="zone" onChange={vi.fn()} />);
    expect((screen.getByLabelText("zone") as HTMLSelectElement).value).toBe("amount");
  });

  it("is not there for a column that is no time", () => {
    const { container } = render(<TimeZoneSelect column={COLUMNS[1]} columns={COLUMNS} label="zone" onChange={vi.fn()} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("UnusedTimeZone", () => {
  it("names the time zone column that no time uses", () => {
    const spec = { source: { connector: "file_csv" }, columns: COLUMNS } as unknown as ObjectSpec;
    render(<UnusedTimeZone spec={spec} />);
    expect(screen.getByText("No time column uses time_zone")).toBeTruthy();
  });
});
