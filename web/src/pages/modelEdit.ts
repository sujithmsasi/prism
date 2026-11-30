// Pure helpers for the model designer. Core validates and runs everything; these only edit the draft.
import type { ModelInput, ModelMapping, ModelSpec, PickableInput } from "@/api";

const RESERVED = new Set(["as", "by", "do", "if", "in", "is", "of", "on", "or", "to", "all", "and", "end", "for", "not", "set", "from", "join", "left", "case", "when", "with", "select", "where", "order", "group"]);

/** Short alias from a name's initials (gl_journal_line -> gjl), unique among the taken ones. Mirrors core. */
export function aliasFor(ref: string, taken: string[]): string {
  const words = ref.split("_").filter(Boolean);
  let base = words.length > 1 ? words.map((w) => w[0]).join("") : ref.slice(0, 8);
  if (!/^[a-z]/.test(base)) base = `t${base}`;
  let alias = base;
  let n = 2;
  while (taken.includes(alias) || RESERVED.has(alias)) alias = `${base}${n++}`;
  return alias;
}

export function emptySpec(domain: string): ModelSpec {
  return {
    domain,
    model: "",
    layer: "base",
    description: "",
    owner: "domain owner",
    inputs: [],
    build: { mode: "mapping", mapping: { primary: "", joins: [], filters: [], columns: [] } },
    key: [],
    tests: { generated: ["key_unique", "key_not_null", "row_counts"], business: [] },
  };
}

export function addInput(spec: ModelSpec, pick: Pick<PickableInput, "ref" | "kind">): ModelSpec {
  if (spec.inputs.some((i) => i.ref === pick.ref)) return spec;
  const alias = aliasFor(pick.ref, spec.inputs.map((i) => i.alias));
  const input: ModelInput = { ref: pick.ref, alias, kind: pick.kind };
  const next = { ...spec, inputs: [...spec.inputs, input] };
  const m = spec.build.mapping;
  if (spec.build.mode === "mapping" && m && !m.primary) next.build = { ...spec.build, mapping: { ...m, primary: alias } };
  return next;
}

export function removeInput(spec: ModelSpec, alias: string): ModelSpec {
  const inputs = spec.inputs.filter((i) => i.alias !== alias);
  const m = spec.build.mapping;
  if (spec.build.mode !== "mapping" || !m) return { ...spec, inputs };
  const uses = (expr: string) => new RegExp(`\\b${alias}\\.`).test(expr);
  const mapping: ModelMapping = {
    primary: m.primary === alias ? (inputs[0]?.alias ?? "") : m.primary,
    joins: m.joins.filter((j) => j.input !== alias).map((j) => ({ ...j, on: j.on.filter((k) => !uses(k.left)) })),
    filters: m.filters.filter((f) => !uses(f)),
    columns: m.columns.filter((c) => !uses(c.expr)),
  };
  return { ...spec, inputs, build: { ...spec.build, mapping }, key: spec.key.filter((k) => mapping.columns.some((c) => c.name === k)) };
}

/** Same SQL as core's compile_mapping, for "Edit as SQL" without a round trip. */
export function compileMapping(m: ModelMapping): string {
  const cols = m.columns.map((c) => `${c.expr} AS ${c.name}`).join(",\n  ");
  let sql = `SELECT\n  ${cols}\nFROM ${m.primary}`;
  for (const j of m.joins) {
    const cond = j.on.map((k) => `${k.left} = ${j.input}.${k.right}`).join(" AND ");
    sql += `\n${j.how === "left" ? "LEFT JOIN" : "JOIN"} ${j.input} ON ${cond}`;
  }
  if (m.filters.length) sql += "\nWHERE " + m.filters.map((f) => `(${f})`).join("\n  AND ");
  return sql;
}

export function toSql(spec: ModelSpec): ModelSpec {
  if (spec.build.mode === "sql" || !spec.build.mapping) return spec;
  return { ...spec, build: { mode: "sql", sql: compileMapping(spec.build.mapping), mapping: null } };
}

/** Columns that can sit on the left of a join: every column of the inputs joined before `alias`. */
export function leftColumns(spec: ModelSpec, alias: string, columnsOf: (ref: string) => string[]): string[] {
  const m = spec.build.mapping;
  if (!m) return [];
  const order = [m.primary, ...m.joins.map((j) => j.input)];
  const idx = order.indexOf(alias);
  const before = idx === -1 ? order : order.slice(0, idx);
  return before.flatMap((a) => {
    const ref = spec.inputs.find((i) => i.alias === a)?.ref;
    return ref ? columnsOf(ref).map((c) => `${a}.${c}`) : [];
  });
}

export function parseKey(text: string): string[] {
  return text.split(/[,\s]+/).map((s) => s.trim()).filter(Boolean);
}
