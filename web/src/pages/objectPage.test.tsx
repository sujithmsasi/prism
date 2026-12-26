// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { ObjectSpec } from "../api";
import { KeyAndBaseBadges } from "./ObjectPage";

afterEach(cleanup);

describe("KeyAndBaseBadges", () => {
  it("wraps its badges so long values stay inside the card", () => {
    const spec = {
      source: { connector: "file_csv" },
      datalake: { history: "scd2" },
      base: { enabled: true, history: "scd1", dedupe: "exact_duplicates" },
      schema_change: "stop_and_flag",
    } as unknown as ObjectSpec;
    render(<KeyAndBaseBadges spec={spec} />);
    const box = screen.getByTestId("key-base-badges");
    expect(box.className).toContain("flex-wrap");
    expect(box.textContent).toContain("Dedupe Exact duplicates");
    expect(box.textContent).toContain("Schema change Stop and flag");
  });
});
