import { describe, expect, it } from "vitest";
import type { ObjectSpec } from "../api";
import {
  addBusinessTest,
  addColumn,
  blankToNull,
  describeLoc,
  errorsAt,
  keyUniqueNote,
  moveKey,
  pullsRecords,
  removeBusinessTest,
  removeColumn,
  setBase,
  toggleGenerated,
  toggleKey,
  unusedTimeZones,
  updateBusinessTest,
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

  it("keeps history in a 1:1 base table that starts now, and changes no table that is live", () => {
    expect(setBase(spec, true, null).base).toMatchObject({ enabled: true, history: "scd2" });
    expect(setBase(spec, true, { ...spec, base: { ...spec.base, enabled: true } }).base).toMatchObject({ enabled: true, history: "scd1" });
    expect(setBase(spec, false, null).base).toMatchObject({ enabled: false, history: "scd1" });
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


describe("business tests", () => {
  it("adds as many tests as needed, with free names, and removes any of them", () => {
    let s = spec;
    for (let i = 0; i < 5; i++) s = addBusinessTest(s);
    expect(s.tests.business.map((b) => b.name)).toEqual(["rule_1", "rule_2", "rule_3", "rule_4", "rule_5"]);
    s = removeBusinessTest(s, 1);
    expect(s.tests.business.map((b) => b.name)).toEqual(["rule_1", "rule_3", "rule_4", "rule_5"]);
    s = addBusinessTest(s);
    expect(new Set(s.tests.business.map((b) => b.name)).size).toBe(5);
    s = updateBusinessTest(s, 0, { name: "net_is_gross_minus_fees", rule: "net = gross - fees" });
    expect(s.tests.business[0]).toMatchObject({ name: "net_is_gross_minus_fees", rule: "net = gross - fees", status: "active" });
    expect(spec.tests.business).toHaveLength(0);
  });
});

describe("key_unique on change files (D109)", () => {
  const cdc = {
    ...spec,
    source: { ...spec.source, connector: "cdc", op_column: "op", sequence_column: "header__change_seq" },
  } as ObjectSpec;

  it("explains the CDC form of key_unique", () => {
    expect(keyUniqueNote(cdc)).toContain("key plus header__change_seq");
    expect(keyUniqueNote(cdc)).toContain("one current row per key");
  });

  it("says nothing for other sources or when the test is off", () => {
    expect(keyUniqueNote(spec)).toBeNull();
    expect(keyUniqueNote({ ...cdc, tests: { generated: ["row_counts"], business: [] } })).toBeNull();
  });
});

describe("pullsRecords (D120)", () => {
  it("is true for the Bulk API (the default) and the REST API only", () => {
    expect(pullsRecords(undefined)).toBe(true);
    expect(pullsRecords("bulk_api")).toBe(true);
    expect(pullsRecords("rest_api")).toBe(true);
    expect(pullsRecords("appflow")).toBe(false);
    expect(pullsRecords("pubsub_api")).toBe(false);
  });
});

describe("time zones (D220)", () => {
  const zoned: ObjectSpec = {
    ...spec,
    columns: [col("a"), { ...col("booked_at"), type: "timestamp", time_zone_from: "zone" }, col("zone"), col("other_time_zone")],
    key: ["a"],
  };

  it("follows a renamed time zone column, and forgets a removed one", () => {
    expect(updateColumn(zoned, 2, { name: "zone_code" }).columns[1].time_zone_from).toBe("zone_code");
    const cleared = updateColumn(zoned, 2, { name: "" }); // the name box is emptied, then typed in again
    expect(updateColumn(cleared, 2, { name: "z" }).columns[1].time_zone_from).toBe("z");
    expect(removeColumn(zoned, 2).columns[1].time_zone_from).toBeNull();
  });

  it("forgets the time zone when the column is no longer a time", () => {
    expect(updateColumn(zoned, 1, { type: "string" }).columns[1].time_zone_from).toBeNull();
  });

  it("names a time zone column that no time uses", () => {
    expect(unusedTimeZones(zoned)).toEqual([]); // every time has its time zone
    const open = updateColumn(zoned, 1, { time_zone_from: null });
    expect(unusedTimeZones(open)).toEqual(["other_time_zone"]);
    expect(unusedTimeZones({ ...open, columns: [col("a"), col("time_zone")] })).toEqual([]); // no time in the file
    const inUtc = { ...open, columns: [{ ...col("created_at_utc"), type: "timestamp" }, col("time_zone")] };
    expect(unusedTimeZones(inUtc)).toEqual([]); // the name says that the time is in UTC
    expect(unusedTimeZones({ ...open, source: { ...open.source, connector: "rest_api" } })).toEqual([]);
  });
});
