import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { RunMessage, summarizeRunMessage } from "./RunMessage";

const SPARK =
  "Spark SQL failed: [UNRESOLVED_COLUMN.WITH_SUGGESTION] A column, variable, or function parameter with name `arpr`.`load_timestamp` cannot be resolved. " +
  "Did you mean one of the following? [`arpr`.`acquirer`, `arpr`.`airline_data`, `arpr`.`created_at`, `arpr`.`device`, `arpr`.`metadata`]. SQLSTATE: 42703; line 6 pos 15; " +
  "'Project ['p.psp_reference AS psp_reference#438, 'p.company_account AS company_account#439] +- 'Filter ('p.rn = 1)";

describe("run messages", () => {
  it("turns a Spark unresolved-column dump into one readable line", () => {
    const { summary, long } = summarizeRunMessage(SPARK);
    expect(summary).toBe("Spark SQL failed: column arpr.load_timestamp does not exist in the input. Closest columns: arpr.acquirer, arpr.airline_data, arpr.created_at, arpr.device, arpr.metadata.");
    expect(long).toBe(true);
  });

  it("cuts other engine errors at the plan dump and keeps short messages whole", () => {
    expect(summarizeRunMessage("Spark SQL failed: something broke; line 3 pos 1; 'Project [a#1]").summary).toBe("Spark SQL failed: something broke");
    expect(summarizeRunMessage("Wrote 11 rows to base.x (0 new keys, 11 kept).")).toEqual({ summary: "Wrote 11 rows to base.x (0 new keys, 11 kept).", long: false });
  });

  it("hides the full text until asked, in a scrolling box", () => {
    render(<RunMessage message={SPARK} />);
    expect(screen.queryByText(/Filter/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Show details/ }));
    const box = screen.getByText(/Filter/);
    expect(box.tagName).toBe("PRE");
    expect(box.className).toContain("max-h-64");
  });
});
