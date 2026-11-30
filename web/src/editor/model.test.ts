import { describe, expect, it } from "vitest";
import type { ObjectSpec } from "../api";
import {
  addColumn,
  blankToNull,
  describeLoc,
  errorsAt,
  moveKey,
  removeColumn,
  toggleGenerated,
  toggleKey,
  updateColumn,
} from "./model";

const col = (name: string, required = false) => ({
  name,
  source: name.toUpperCase(),
  type: "string",
  required,
  pattern: null,
  time_zone_from: null,
  description: null,
});

const spec: ObjectSpec = {
  spec_version: 1,
  domain: "d",
  object: "o",
  description: null,
  owner: "x",
  source: { system: "s", connector: "file_csv", location: "l", file_pattern: "*.csv", description: null },
  freshness_tier: "end_of_day",
  load_mode: "incremental_file",
  columns: [col("a", true), col("b"), col("c")],
  key: ["a", "b"],
  key_description: null,
  base: { history: "scd1", dedupe: "exact_duplicates", description: null },
  schema_change: "stop_and_flag",
  tests: { generated: ["key_unique", "row_counts"], business: [] },
};

describe("spec editor model", () => {
  it("renaming a key column renames it in the key", () => {
    const next = updateColumn(spec, 1, { name: "b2" });
    expect(next.key).toEqual(["a", "b2"]);
    expect(next.columns[1].name).toBe("b2");
    expect(spec.columns[1].name).toBe("b"); // unchanged input
  });

  it("toggles and reorders the key", () => {
    expect(toggleKey(spec, "c").key).toEqual(["a", "b", "c"]);
    expect(toggleKey(spec, "a").key).toEqual(["b"]);
    expect(moveKey(spec, 1, -1).key).toEqual(["b", "a"]);
    expect(moveKey(spec, 0, -1)).toBe(spec);
  });

  it("adds and removes columns, dropping removed ones from the key", () => {
    const added = addColumn(spec);
    expect(added.columns).toHaveLength(4);
    expect(added.columns[3].name).toBe("new_column_4");
    expect(removeColumn(spec, 1).key).toEqual(["a"]);
  });

  it("keeps generated tests in the standard order", () => {
    expect(toggleGenerated(spec, "key_not_null").tests.generated).toEqual(["key_unique", "key_not_null", "row_counts"]);
    expect(toggleGenerated(spec, "row_counts").tests.generated).toEqual(["key_unique"]);
  });

  it("maps errors to fields", () => {
    const errors = [
      { loc: ["columns", "1", "name"], msg: "bad name" },
      { loc: ["key"], msg: "bad key" },
    ];
    expect(errorsAt(errors, ["columns", 1])).toHaveLength(1);
    expect(errorsAt(errors, ["columns", 0])).toHaveLength(0);
    expect(errorsAt(errors, ["key"])[0].msg).toBe("bad key");
    expect(describeLoc(["columns", "1", "name"])).toBe("columns › #2 › name");
    expect(describeLoc([])).toBe("Spec");
    expect(blankToNull("  ")).toBeNull();
  });
});
