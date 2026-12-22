import { describe, expect, it } from "vitest";
import { checkTone, diffLines, formatCell, formatTime, humanize, plainError, runStatus } from "./format";
import { parseRoute, href } from "./router";

describe("format", () => {
  it("labels run statuses like the CLI outcomes", () => {
    expect(runStatus("succeeded")).toEqual({ label: "Loaded", tone: "good" });
    expect(runStatus("stopped_schema_change").tone).toBe("warn");
    expect(runStatus("stopped_tests_failed").tone).toBe("bad");
    expect(runStatus("something_new")).toEqual({ label: "something_new", tone: "muted" });
    expect(checkTone("pass")).toBe("good");
    expect(checkTone("FAIL")).toBe("bad");
    expect(checkTone("warn")).toBe("warn");
  });

  it("formats values and times", () => {
    expect(humanize("end_of_day")).toBe("End of day");
    expect(formatCell(null)).toBe("");
    expect(formatCell("12.30")).toBe("12.30");
    const now = new Date("2026-11-30T12:00:00Z");
    expect(formatTime(null, now)).toBe("never");
    expect(formatTime("2026-11-30T11:59:30Z", now)).toBe("just now");
    expect(formatTime("2026-11-30T11:30:00Z", now)).toBe("30 min ago");
  });

  it("diffs lines", () => {
    const d = diffLines("a\nb\nc\n", "a\nc\nd\n");
    expect(d).toEqual([
      { kind: "same", text: "a" },
      { kind: "del", text: "b" },
      { kind: "same", text: "c" },
      { kind: "add", text: "d" },
    ]);
    expect(diffLines("x", "x")).toEqual([{ kind: "same", text: "x" }]);
  });
});

describe("router", () => {
  it("round-trips routes", () => {
    expect(parseRoute("")).toEqual({ page: "home" });
    expect(parseRoute(href.domain("finance_accounting"))).toEqual({ page: "domain", domain: "finance_accounting" });
    expect(parseRoute(href.object("d", "o", "tests"))).toEqual({ page: "object", domain: "d", object: "o", tab: "tests" });
    expect(parseRoute("#/objects/d/o")).toMatchObject({ tab: "spec" });
    expect(parseRoute(href.edit("d", "o", "b_1"))).toEqual({ page: "edit", domain: "d", object: "o", event: "b_1" });
    expect(parseRoute(href.edit("d", "o"))).toMatchObject({ event: null });
  });

  it("says errors in plain words (D142)", () => {
    expect(plainError(new Error("409: batch_101.csv was loaded before."))).toBe("batch_101.csv was loaded before.");
    expect(plainError(new TypeError("Failed to fetch"))).toMatch(/cannot reach its server/);
    expect(plainError(new Error("500: Internal Server Error"))).toMatch(/details are on the App logs page/);
    expect(plainError(new Error("404: Not Found"))).toMatch(/renamed or deleted/);
    expect(plainError(new Error("500: Object of type datetime is not JSON serializable"))).not.toMatch(/serializable/);
    expect(plainError(new Error('422: [{"loc":["body","object_name"],"msg":"Field required"}]'))).toBe(
      "Please check the form. object name is missing.",
    );
    expect(plainError(new Error('422: [{"path":"refresh","message":"an intraday table is refreshed more than once a day."}]'))).toBe(
      "Please check the form. refresh: an intraday table is refreshed more than once a day.",
    );
    expect(plainError('422: [{"path":"spec","message":"Name an input"}]')).toBe("Please check the form. Name an input.");
    expect(plainError("")).toBe("Something went wrong. Please try again.");
  });
});

describe("diffLines on a spec with a thousand columns", () => {
  it("finds changes far apart quickly", () => {
    const before = Array.from({ length: 8000 }, (_, i) => (i % 2 ? "type: string" : `name: c${i}`));
    const after = [...before];
    after[10] = "name: first";
    after[7990] = "name: last";
    const began = performance.now();
    const changed = diffLines(before.join("\n"), after.join("\n")).filter((d) => d.kind !== "same");
    expect(changed.map((d) => `${d.kind} ${d.text}`)).toEqual(["del name: c10", "add name: first", "del name: c7990", "add name: last"]);
    expect(performance.now() - began).toBeLessThan(1000);
  });
});
