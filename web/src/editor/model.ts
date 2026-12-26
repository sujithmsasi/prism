// Pure edits on a spec draft. The editor calls these; validation stays in core (the API).
import type { Column, FieldError, ObjectSpec } from "../api";

export const TYPES = ["string", "int", "bigint", "boolean", "date", "timestamp", "decimal(18,2)", "decimal(18,8)"];
export const GENERATED_TESTS = ["key_unique", "key_not_null", "required_not_null", "types_parse", "patterns", "row_counts"];

export function updateColumn(spec: ObjectSpec, index: number, patch: Partial<Column>): ObjectSpec {
  const old = spec.columns[index];
  const columns = spec.columns.map((c, i) => (i === index ? { ...c, ...patch } : c));
  let key = spec.key;
  if (patch.name !== undefined && patch.name !== old.name) {
    key = key.map((k) => (k === old.name ? patch.name! : k));
  }
  return { ...spec, columns: withTimeZones(columns, (n) => (n === old.name ? (patch.name ?? n) : n)), key, ...dayCheckWith(spec, (n) => (n === old.name && patch.name !== undefined ? patch.name : n)) };
}

export function addColumn(spec: ObjectSpec): ObjectSpec {
  let n = spec.columns.length + 1;
  while (spec.columns.some((c) => c.name === `new_column_${n}`)) n++;
  const col: Column = {
    name: `new_column_${n}`,
    source: ["file_json", "rest_api"].includes(spec.source.connector) ? `$.new_column_${n}` : `New Column ${n}`,
    type: "string",
    required: false,
    pattern: null,
    time_zone_from: null,
    description: null,
  };
  return { ...spec, columns: [...spec.columns, col] };
}

export function removeColumn(spec: ObjectSpec, index: number): ObjectSpec {
  const name = spec.columns[index].name;
  return { ...spec, columns: withTimeZones(spec.columns.filter((_, i) => i !== index), (n) => (n === name ? null : n)), key: spec.key.filter((k) => k !== name), ...dayCheckWith(spec, (n) => (n === name ? undefined : n)) };
}

/** A time follows its renamed time zone column (D220), and forgets one that is gone. Only a time has a time zone. */
function withTimeZones(columns: Column[], now: (name: string) => string | null): Column[] {
  return columns.map((c) => {
    const from = c.time_zone_from != null && c.type === "timestamp" ? now(c.time_zone_from) : null;
    return from === (c.time_zone_from ?? null) ? c : { ...c, time_zone_from: from };
  });
}

/** Whether the times of this object can take their time zone from a column. A REST API and a database have their own way. */
export const zoneFromColumn = (spec: ObjectSpec): boolean => ["file_csv", "file_json", "cdc"].includes(spec.source.connector);

/** Time zone columns that no time uses, while a time in the file is read as UTC (D220). */
export function unusedTimeZones(spec: ObjectSpec): string[] {
  if (!zoneFromColumn(spec) || !spec.columns.some((c) => c.type === "timestamp" && !c.time_zone_from && !/_(utc|gmt)$/.test(c.name))) return [];
  const used = new Set(spec.columns.map((c) => c.time_zone_from));
  return spec.columns.filter((c) => c.type === "string" && /(^|_)(time_?zone|tz)$/.test(c.name) && !used.has(c.name)).map((c) => c.name);
}

/** The end of day check (D204) follows a renamed column and forgets a removed one. */
function dayCheckWith(spec: ObjectSpec, change: (name: string) => string | undefined): Pick<ObjectSpec, "day_check"> {
  if (!spec.day_check) return {};
  const by = spec.day_check.by;
  const totals = spec.day_check.totals.flatMap((name) => change(name) ?? []);
  return { day_check: totals.length ? { totals, by: (by && change(by)) || null } : null };
}

export function toggleKey(spec: ObjectSpec, name: string): ObjectSpec {
  if (spec.key.includes(name)) return { ...spec, key: spec.key.filter((k) => k !== name) };
  // A key column always goes to the datalake (D182)
  const columns = spec.columns.map((c) => (c.name === name && c.staging_only ? { ...c, staging_only: false } : c));
  return { ...spec, columns, key: [...spec.key, name] };
}

export function moveKey(spec: ObjectSpec, index: number, delta: -1 | 1): ObjectSpec {
  const target = index + delta;
  if (target < 0 || target >= spec.key.length) return spec;
  const key = [...spec.key];
  [key[index], key[target]] = [key[target], key[index]];
  return { ...spec, key };
}

/** The 1:1 base table on or off. One that starts now keeps history, as every new base table does (D214); a live one keeps its setting. */
export function setBase(spec: ObjectSpec, on: boolean, live: ObjectSpec | null): ObjectSpec {
  return { ...spec, base: { ...spec.base, enabled: on, ...(on && !live?.base.enabled ? { history: "scd2" } : {}) } };
}

export function toggleGenerated(spec: ObjectSpec, test: string): ObjectSpec {
  const on = spec.tests.generated.includes(test);
  const generated = on
    ? spec.tests.generated.filter((t) => t !== test)
    : GENERATED_TESTS.filter((t) => t === test || spec.tests.generated.includes(t));
  return { ...spec, tests: { ...spec.tests, generated } };
}

/** How key_unique runs on this object: a CDC batch may hold several changes to one key (D109). */
export function keyUniqueNote(spec: ObjectSpec): string | null {
  if (spec.source.connector !== "cdc" || !spec.tests.generated.includes("key_unique")) return null;
  const seq = spec.source.sequence_column || "the sequence column";
  return `On change files, key_unique checks the key plus ${seq} in staging, leaving out the "before" copies. After the changes apply, it checks one current row per key in the datalake.`;
}

/** A new, empty business test with a free snake_case name (rule_1, rule_2, ...); the rule is filled in by hand. */
export function addBusinessTest(spec: ObjectSpec): ObjectSpec {
  const taken = new Set(spec.tests.business.map((b) => b.name));
  let n = spec.tests.business.length + 1;
  while (taken.has(`rule_${n}`)) n += 1;
  const test = { name: `rule_${n}`, rule: "", description: null, status: "active" as const };
  return { ...spec, tests: { ...spec.tests, business: [...spec.tests.business, test] } };
}

export function removeBusinessTest(spec: ObjectSpec, index: number): ObjectSpec {
  return { ...spec, tests: { ...spec.tests, business: spec.tests.business.filter((_, i) => i !== index) } };
}

export function updateBusinessTest(spec: ObjectSpec, index: number, patch: Partial<ObjectSpec["tests"]["business"][number]>): ObjectSpec {
  const business = spec.tests.business.map((b, i) => (i === index ? { ...b, ...patch } : b));
  return { ...spec, tests: { ...spec.tests, business } };
}

/** Errors whose field path starts with the given path, for example ["columns", "3"]. */
export function errorsAt(errors: FieldError[], path: (string | number)[]): FieldError[] {
  const p = path.map(String);
  return errors.filter((e) => p.every((part, i) => e.loc[i] === part));
}

export function describeLoc(loc: string[]): string {
  if (loc.length === 0) return "Spec";
  return loc.map((p) => (/^\d+$/.test(p) ? `#${Number(p) + 1}` : p)).join(" › ");
}

/** Empty strings from inputs become null so optional fields drop out of the YAML. */
export function blankToNull(value: string): string | null {
  return value.trim() === "" ? null : value;
}

/** Salesforce APIs whose Run now pulls records from the org and that track deletes themselves (D120). */
export function pullsRecords(api: string | undefined | null): boolean {
  return (api ?? "bulk_api") === "bulk_api" || api === "rest_api";
}
