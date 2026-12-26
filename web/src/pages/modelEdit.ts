// Pure helpers for the model designer. Core validates and runs everything; these only edit the draft.
import { joinNotes, type FlowNode } from "@/components/SqlFlow";
import type { CheckRewrite, CodeColumn, ColumnTotal, JoinOp, LinkOptions, ModelExample, ModelInput, ModelLink, ModelLoad, ModelMapping, ModelRule, ModelSpec, ModelStep, ModelTestResult, PickableInput, StepHints, StepKeep, StepType, TargetColumn } from "@/api";

// The same words as RESERVED in core's modelling.py: an input with one of these as its short name breaks the SQL.
const RESERVED = new Set(["as", "at", "by", "do", "if", "in", "is", "of", "on", "or", "to", "all", "and", "any", "asc", "end",
  "for", "not", "set", "top", "use", "desc", "from", "full", "into", "join", "left", "like", "null",
  "only", "over", "some", "then", "true", "case", "cast", "else", "when", "with", "false", "group",
  "inner", "limit", "order", "outer", "right", "table", "union", "using", "where", "select"]);

/** Short alias from a name's initials (gl_journal_line -> gjl), unique among the taken ones. A name of one word is its
 *  own short name and is not cut (D228). Mirrors core. */
export function aliasFor(ref: string, taken: string[]): string {
  const words = ref.split("_").filter(Boolean);
  let base = words.length > 1 ? words.map((w) => w[0]).join("") : (words[0] ?? ref);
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

/** What a person sets on a model and no suggestion or agent draft may change (D183). `inputs`: the ones of the new draft. */
export function ownSettings(spec: ModelSpec, inputs: ModelInput[] = spec.inputs): Partial<ModelSpec> & Pick<ModelSpec, "owner"> {
  const history = keepsHistory(spec) ? { history: spec.history, versions: spec.versions, load: spec.load } : {}; // it needs its load
  return { owner: spec.owner, freshness_tier: spec.freshness_tier, refresh: spec.refresh, day_check: checksOf(spec, inputs), master_type: spec.master_type,
    surrogate_key: spec.surrogate_key, surrogate_key_type: spec.surrogate_key_type, links: spec.links, codes: spec.codes, ...history };
}

/** The lines of the end of day check whose input is still there (D209). */
function checksOf(spec: ModelSpec, inputs: ModelInput[]): ModelSpec["day_check"] {
  const lines = spec.day_check?.lines.filter((ln) => inputs.some((i) => i.alias === ln.input)) ?? [];
  return lines.length ? { lines } : null;
}

/** Why an input cannot have this short name, in words for the page; null when it can. */
export function aliasProblem(spec: ModelSpec, index: number, alias: string): string | null {
  if (!/^[a-z][a-z0-9_]*$/.test(alias)) return "Use small letters, digits and underscores. Start with a letter.";
  if (RESERVED.has(alias)) return "This word has a meaning in SQL. Choose another.";
  const other = spec.inputs.find((x, i) => i !== index && x.alias === alias);
  if (other) return `${other.ref} already uses this short name.`;
  // A step is read by its name like an input, so the two cannot have one name (D228).
  return spec.build.mode === "steps" && spec.build.steps?.some((s) => s.name === alias) ? "A step of the model has this name. Choose another." : null;
}

/** Another name for an input, also where the visual mapping (D221), the worked examples and the end of day check read
 *  it. The SQL or the steps of a model are text that core reads, so core puts the new name there (D228). */
export function renameInput(spec: ModelSpec, index: number, alias: string): ModelSpec {
  const old = spec.inputs[index].alias;
  const inputs = spec.inputs.map((x, i) => (i === index ? { ...x, alias } : x));
  const sql = (text: string) => text.replace(new RegExp(`\\b${old}\\.`, "g"), `${alias}.`);
  const next = { ...spec, inputs };
  if (spec.tests.examples?.some((e) => e.inputs && old in e.inputs)) {
    const examples = spec.tests.examples.map((e) => (!e.inputs ? e : { ...e, inputs: Object.fromEntries(Object.entries(e.inputs).map(([a, rows]) => [a === old ? alias : a, rows])) }));
    next.tests = { ...spec.tests, examples };
  }
  const m = spec.build.mapping;
  if (spec.build.mode === "mapping" && m && old) {
    next.build = { ...spec.build, mapping: {
      primary: m.primary === old ? alias : m.primary,
      joins: m.joins.map((j) => ({ ...j, input: j.input === old ? alias : j.input, on: j.on.map((k) => (k.left ? { ...k, left: sql(k.left) } : k)) })),
      filters: m.filters.map(sql),
      columns: m.columns.map((c) => ({ ...c, expr: sql(c.expr) })),
    } };
  }
  if (!spec.day_check) return next;
  const lines = spec.day_check.lines.map((ln) => (ln.input !== old ? ln : {
    ...ln, input: alias, input_value: sql(ln.input_value), ...(ln.input_where ? { input_where: sql(ln.input_where) } : {}),
  }));
  return { ...next, day_check: { lines } };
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
  if (spec.day_check) spec = { ...spec, day_check: checksOf(spec, inputs) };
  const m = spec.build.mapping;
  if (spec.build.mode !== "mapping" || !m) return { ...spec, inputs };
  const uses = (expr: string) => new RegExp(`\\b${alias}\\.`).test(expr);
  const mapping: ModelMapping = {
    primary: m.primary === alias ? (inputs[0]?.alias ?? "") : m.primary,
    // A join that loses its last pair of columns has only fixed values left, which would pair every row with every row.
    // Its pairs go, so core asks for a pair, as it did before fixed values (D225).
    joins: m.joins.filter((j) => j.input !== alias).map((j) => {
      const on = j.on.filter((k) => !k.left || !uses(k.left));
      return { ...j, on: on.length < j.on.length && !on.some((k) => k.left) ? [] : on };
    }),
    filters: m.filters.filter((f) => !uses(f)),
    columns: m.columns.filter((c) => !uses(c.expr)),
  };
  return { ...spec, inputs, build: { ...spec.build, mapping }, key: spec.key.filter((k) => mapping.columns.some((c) => c.name === k)) };
}

// Totals for each group (D223). The same table and rules as core's model_spec.py.
const TOTAL_SQL: Record<ColumnTotal, (expr: string) => string> = {
  sum: (e) => `SUM(${e})`, count: (e) => `COUNT(${e})`, count_distinct: (e) => `COUNT(DISTINCT ${e})`, min: (e) => `MIN(${e})`,
  max: (e) => `MAX(${e})`, avg: (e) => `AVG(${e})`, own: (e) => e,
};
const FIXED_VALUE = /^[ \t\r\n]*(-?[0-9]+(\.[0-9]+)?|'([^']|'')*'|:[a-z_][a-z0-9_]*|null|true|false)[ \t\r\n]*$/i;

/** What a person picks under Total. `rows` counts the rows of a group, so it has no expression to type. */
export type TotalChoice = ColumnTotal | "rows" | "";
export const TOTAL_CHOICES: { value: Exclude<TotalChoice, "">; label: string }[] = [
  { value: "sum", label: "Sum" },
  { value: "rows", label: "Count of rows" },
  { value: "count", label: "Count of values" },
  { value: "count_distinct", label: "Count of different values" },
  { value: "min", label: "Smallest" },
  { value: "max", label: "Largest" },
  { value: "avg", label: "Average" },
  { value: "own", label: "Own formula with totals" },
];

export const totalChoice = (c: TargetColumn): TotalChoice => (c.total === "count" && c.expr.trim() === "*" ? "rows" : c.total ?? "");

/** The expressions a mapping with totals is grouped by; null for a mapping with no total. */
function groupBy(m: ModelMapping): string[] | null {
  if (!m.columns.some((c) => c.total)) return null;
  return [...new Set(m.columns.filter((c) => !c.total && !FIXED_VALUE.test(c.expr)).map((c) => c.expr.trim()))];
}

/** The columns that say what one row of a mapping with totals is; null for a mapping with no total. */
export function groupColumns(m: ModelMapping): string[] | null {
  if (!m.columns.some((c) => c.total)) return null;
  return m.columns.filter((c) => c.name && !c.total && !FIXED_VALUE.test(c.expr)).map((c) => c.name);
}

/** Make a target column a total, or a plain value again. A total is never a key column. */
export function setTotal(spec: ModelSpec, index: number, choice: TotalChoice): ModelSpec {
  const m = spec.build.mapping;
  if (!m) return spec;
  const columns = m.columns.map((c, i) => {
    if (i !== index) return c;
    const { total: _was, ...plain } = c;
    const expr = choice === "rows" ? "*" : c.expr.trim() === "*" ? "" : c.expr;
    return choice ? { ...plain, expr, total: choice === "rows" ? "count" as const : choice } : { ...plain, expr };
  });
  const key = choice ? spec.key.filter((k) => k !== m.columns[index].name) : spec.key;
  return { ...spec, key, build: { ...spec.build, mapping: { ...m, columns } } };
}

// The tick list of columns (D224) ---------------------------------------------------------------------

const copies = (c: TargetColumn, alias: string, column: string) => !c.total && c.expr.trim() === `${alias}.${column}`;

/** Whether a column of an input is a target column as it is: not worked out, and not a total. */
export const isTicked = (m: ModelMapping, alias: string, column: string): boolean => m.columns.some((c) => copies(c, alias, column));

function ticked(spec: ModelSpec, alias: string, columns: string[], on: boolean): ModelSpec {
  const m = spec.build.mapping;
  if (!m) return spec;
  if (!on) {
    const gone = m.columns.filter((c) => columns.some((col) => copies(c, alias, col)));
    if (!gone.length) return spec;
    const left = m.columns.filter((c) => !gone.includes(c));
    return { ...spec, key: spec.key.filter((k) => !gone.some((c) => c.name === k)), build: { ...spec.build, mapping: { ...m, columns: left } } };
  }
  const added = [...m.columns];
  for (const column of columns.filter((col) => !isTicked(m, alias, col))) {
    const taken = added.map((c) => c.name);
    added.push({ name: taken.includes(column) ? uniqueName(`${alias}_${column}`, taken) : column, expr: `${alias}.${column}` });
  }
  return added.length === m.columns.length ? spec : { ...spec, build: { ...spec.build, mapping: { ...m, columns: added } } };
}

/** A tick on a column of an input: the column becomes a target column, under the name of the input when another
 *  column has its name. Without the tick it goes, also from the key. A worked-out column and a total stay. */
export const tickColumn = (spec: ModelSpec, alias: string, column: string, on: boolean): ModelSpec => ticked(spec, alias, [column], on);

/** The same for every column of an input. */
export const tickAll = (spec: ModelSpec, alias: string, columns: string[], on: boolean): ModelSpec => ticked(spec, alias, columns, on);

// A join with a fixed value or another sign (D225). The same rules as core's model_spec.py.

export const JOIN_OPS: { value: JoinOp; label: string }[] = [
  { value: "=", label: "=" }, { value: "<>", label: "≠" }, { value: "<", label: "<" }, { value: "<=", label: "≤" }, { value: ">", label: ">" }, { value: ">=", label: "≥" },
];
const TURNED: Record<JoinOp, JoinOp> = { "=": "=", "<>": "<>", "<": ">", "<=": ">=", ">": "<", ">=": "<=" };
const JOIN_VALUE = /^(-?[0-9]+(\.[0-9]+)?|'([^']|'')*'|(date|timestamp) *'[^']*'|:[a-z_][a-z0-9_]*|true|false)$/i;

/** What a person typed as the fixed value of a join, as SQL: a text gets its quotes, the rest stays. */
export function asJoinValue(text: string): string {
  const v = text.trim();
  return !v || JOIN_VALUE.test(v) ? v : `'${v.replace(/'/g, "''")}'`;
}

type Pair = ModelMapping["joins"][number]["on"][number];
const signOf = (op: JoinOp | undefined) => (op && op !== "=" ? { op } : {});

/** A pair that compares with a column, with a fixed value, or with another sign. The sign `=` is left out, as in core. */
export const pairWithLeft = (k: Pair, left: string): Pair => ({ left, ...signOf(k.op), right: k.right });
export const pairWithValue = (k: Pair, value: string): Pair => ({ value, ...signOf(k.op), right: k.right });
export const pairWithOp = (k: Pair, op: JoinOp): Pair => {
  const { op: _was, ...rest } = k;
  return { ...rest, ...signOf(op) };
};

const pairSql = (k: Pair, input: string) => `${k.value != null ? k.value : k.left} ${k.op ?? "="} ${input}.${k.right}`;

/** Same SQL as core's compile_mapping, for "Edit as SQL" without a round trip. */
export function compileMapping(m: ModelMapping): string {
  const cols = m.columns.map((c) => `${c.total ? TOTAL_SQL[c.total](c.expr) : c.expr} AS ${c.name}`).join(",\n  ");
  let sql = `SELECT\n  ${cols}\nFROM ${m.primary}`;
  for (const j of m.joins) {
    const cond = j.on.map((k) => pairSql(k, j.input)).join(" AND ");
    sql += `\n${j.how === "left" ? "LEFT JOIN" : "JOIN"} ${j.input} ON ${cond}`;
  }
  if (m.filters.length) sql += "\nWHERE " + m.filters.map((f) => `(${f})`).join("\n  AND ");
  const groups = groupBy(m);
  if (groups?.length) sql += "\nGROUP BY\n  " + groups.join(",\n  ");
  return sql;
}

export function toSql(spec: ModelSpec): ModelSpec {
  if (spec.build.mode === "sql" || !spec.build.mapping) return spec;
  return { ...spec, build: { mode: "sql", sql: compileMapping(spec.build.mapping), mapping: null } };
}

// Keeping what a switch replaces (D197) -------------------------------------------------------------

/** What a person calls the way a model is built. */
export const BUILD_NAME: Record<ModelSpec["build"]["mode"], string> = { mapping: "visual mapping", sql: "SQL", steps: "steps" };

/** Whether there is work in the build that a person would miss. */
export function hasBuild(spec: ModelSpec): boolean {
  const b = spec.build;
  if (b.mode === "sql") return !!b.sql?.trim();
  return b.mode === "steps" ? !!b.steps?.length : !!b.mapping?.columns.length;
}

export const sameBuild = (a: ModelSpec, b: ModelSpec): boolean =>
  a.build.mode === b.build.mode &&
  (a.build.mode === "sql" ? a.build.sql?.trim() === b.build.sql?.trim()
    : a.build.mode === "steps" ? JSON.stringify([a.build.steps, a.build.output]) === JSON.stringify([b.build.steps, b.build.output])
      : JSON.stringify(a.build.mapping) === JSON.stringify(b.build.mapping));

/** A suggested mapping put into the model. Only the mapping and the key change; the settings and tests stay. */
export function withSuggestion(spec: ModelSpec, suggested: ModelSpec): ModelSpec {
  const base = spec.load?.rebuild === "changed" && spec.key.join() !== suggested.key.join() ? buildAllRows(spec) : spec;
  return { ...base, description: spec.description || suggested.description, build: suggested.build, key: suggested.key };
}

/** The earlier build again, with the key, tests and inputs it was written for. Inputs added since then stay. */
export function bringBack(spec: ModelSpec, earlier: ModelSpec): ModelSpec {
  const added = spec.inputs.filter((i) => !earlier.inputs.some((e) => e.ref === i.ref || e.alias === i.alias));
  const inputs = [...earlier.inputs, ...added];
  return {
    ...spec,
    inputs,
    day_check: checksOf(spec, inputs),
    build: earlier.build,
    key: earlier.key,
    tests: earlier.tests,
    params: earlier.params,
    load: earlier.load,
  };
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

type JoinPair = ModelMapping["joins"][number]["on"][number];
type ColumnsOf = (ref: string) => string[];

/** The pair of columns a join, or one more pair of it, starts on (D221): the first column of the joined input, its key
 *  first, that has the same name as a column joined before it and is in no pair yet. With no such name, the first
 *  columns, as before. `lefts` are the columns the left side can be, as alias.column. */
function pairOf(lefts: string[], columns: string[], key: string[], taken: JoinPair[]): JoinPair {
  const same = (c: string) => lefts.find((l) => l.split(".")[1] === c);
  const right = [...key, ...columns].find((c) => columns.includes(c) && same(c) && !taken.some((k) => k.right === c));
  return right ? { left: same(right)!, right } : { left: lefts[0] ?? "", right: columns[0] ?? "" };
}

export function nextPair(spec: ModelSpec, alias: string, taken: JoinPair[], columnsOf: ColumnsOf, keyOf: ColumnsOf): JoinPair {
  const ref = spec.inputs.find((i) => i.alias === alias)?.ref ?? "";
  return pairOf(leftColumns(spec, alias, columnsOf), columnsOf(ref), keyOf(ref), taken);
}

const leftAlias = (k: JoinPair) => (k.left ?? "").split(".")[0];

/** Another primary input, with every join still right (D221). The join that brought the new one in is turned round, and
 *  so is each join on the way back to the old primary input: `a.x = b.y` with b joined becomes `b.y = a.x` with a
 *  joined, and `<` becomes `>` (D225). A fixed value of a turned join compares a column of the input that the join
 *  brought in. It moves to the join that brings that input in now, or becomes a filter when that input is the new
 *  primary one, where the person sees it. When the new one was not joined,
 *  or by columns of two inputs, the old primary input is joined to it by the columns with the same name, or by the
 *  first columns when no name is the same: a join needs one pair, and the person sees it and sets it right. A join
 *  that still reads an input after it is left for core to name. */
export function setPrimary(spec: ModelSpec, alias: string, columnsOf: ColumnsOf, keyOf: ColumnsOf): ModelSpec {
  const m = spec.build.mapping;
  if (!m || m.primary === alias) return spec;
  const turned: ModelMapping["joins"] = [];
  const filters: string[] = [];
  let at = alias;
  while (at !== m.primary) {
    const join = m.joins.find((j) => j.input === at);
    const pairs = join?.on.filter((k) => k.left) ?? [];
    const from = pairs.length && new Set(pairs.map(leftAlias)).size === 1 ? leftAlias(pairs[0]) : null;
    if (!join || !from || turned.some((t) => t.input === from)) break;
    const here = at;
    // A fixed value compares a column of `here`. When `here` is the new primary input, no join brings it in, so the value
    // becomes a filter. Else `here` is now joined by the join turned just before this one, and the value goes there.
    const values = join.on.filter((k) => !k.left);
    if (here === alias) filters.push(...values.map((k) => pairSql(k, here)));
    else turned[turned.length - 1].on.push(...values);
    turned.push({ input: from, how: join.how, on: pairs.map((k) => ({ left: `${here}.${k.right}`, ...signOf(TURNED[k.op ?? "="]), right: k.left!.split(".")[1] })) });
    at = from;
  }
  const whole = at === m.primary;
  const done = new Set([alias, ...(whole ? turned.map((t) => t.input) : [m.primary])]);
  const rest = m.joins.filter((j) => !done.has(j.input));
  if (whole) return { ...spec, build: { ...spec.build, mapping: { ...m, primary: alias, joins: [...turned, ...rest], filters: [...m.filters, ...filters] } } };
  const ref = (a: string) => spec.inputs.find((i) => i.alias === a)?.ref ?? "";
  const lefts = columnsOf(ref(alias)).map((c) => `${alias}.${c}`);
  const old = { input: m.primary, how: "left" as const, on: [pairOf(lefts, columnsOf(ref(m.primary)), keyOf(ref(m.primary)), [])] };
  const own = (m.joins.find((j) => j.input === alias)?.on ?? []).filter((k) => !k.left).map((k) => pairSql(k, alias));
  return { ...spec, build: { ...spec.build, mapping: { ...m, primary: alias, joins: [old, ...rest], filters: [...m.filters, ...own] } } };
}

// The flow picture of a visual mapping (D226) ----------------------------------------------------------

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The boxes of the flow picture, from the mapping itself: each input with the columns it is joined on, and the
 *  result. No call to core, so the picture is there before the first column, and the joins can be made in it. */
export function mappingNodes(spec: ModelSpec): FlowNode[] {
  const m = spec.build.mapping;
  if (!m) return [];
  const join = (alias: string) => m.joins.find((j) => j.input === alias);
  const does = [
    ...(m.joins.length ? [`Joins ${count(m.joins.length + 1, "table")}`] : []),
    ...(m.filters.length ? [count(m.filters.length, "filter")] : []),
    ...(m.columns.some((c) => c.total) ? ["groups rows"] : []),
    m.columns.length ? count(m.columns.length, "column") : "No column yet",
  ].join(" · ");
  return [
    ...spec.inputs.map((i): FlowNode => ({
      id: `input:${i.alias}`, title: i.alias, kind: "input", reads: [],
      detail: i.alias === m.primary ? `${i.ref} · primary input` : join(i.alias) ? i.ref : `${i.ref} · not joined`,
      notes: joinNotes((join(i.alias)?.on ?? []).map((k) => pairSql(k, i.alias))),
    })),
    {
      id: "result", title: spec.model || "Result", kind: "result", detail: does[0].toUpperCase() + does.slice(1),
      reads: [m.primary, ...m.joins.map((j) => j.input)].filter((a) => spec.inputs.some((i) => i.alias === a))
        .map((a, n) => ({ id: `input:${a}`, role: n ? "join" : "from" })),
    },
  ];
}

/** A line drawn between two inputs in the flow picture: the one that is not in the mapping yet is joined to the other,
 *  on the columns the two have with the same name. Gives the reason in plain words when no join can be made. */
export function joinByLine(spec: ModelSpec, a: string, b: string, columnsOf: ColumnsOf, keyOf: ColumnsOf): ModelSpec | string {
  const m = spec.build.mapping;
  if (!m || a === b) return spec;
  const inside = (alias: string) => alias === m.primary || m.joins.some((j) => j.input === alias);
  if (inside(a) && inside(b)) return `${b === m.primary ? a : b} is joined already. Change its join in the list of joins.`;
  if (!inside(a) && !inside(b)) return `Join ${a} or ${b} to ${m.primary} first. A join starts from an input that is in the mapping.`;
  const [from, to] = inside(a) ? [a, b] : [b, a];
  const ref = (alias: string) => spec.inputs.find((i) => i.alias === alias)?.ref ?? "";
  const lefts = columnsOf(ref(from)).map((c) => `${from}.${c}`);
  // Every key column of the new input that has the same name on the other side, so that a join on the whole key comes
  // from one line. With no such column, the one pair a join added by hand starts on (D221). `lineJoinNote` says when the
  // result is not the whole key.
  const keyed = keyOf(ref(to)).filter((c) => lefts.includes(`${from}.${c}`)).map((c) => ({ left: `${from}.${c}`, right: c }));
  const on = keyed.length ? keyed : [pairOf(lefts, columnsOf(ref(to)), keyOf(ref(to)), [])];
  return { ...spec, build: { ...spec.build, mapping: { ...m, joins: [...m.joins, { input: to, how: "left", on }] } } };
}

/** What to tell the person after a line made the join of `alias`: nothing when the join has the whole key of that
 *  input. A join on a part of the key, or on columns that only happen to come first, is theirs to check. */
export function lineJoinNote(spec: ModelSpec, alias: string, keyOf: ColumnsOf): string | null {
  const join = spec.build.mapping?.joins.find((j) => j.input === alias);
  if (!join?.on.length) return null;
  const key = keyOf(spec.inputs.find((i) => i.alias === alias)?.ref ?? "");
  if (!join.on.some((k) => (k.left ?? "").split(".")[1] === k.right))
    return `No key column of ${alias} has the same name as a column of ${leftAlias(join.on[0])}. Choose the right columns in the join below.`;
  const held = key.filter((c) => join.on.some((k) => k.right === c)).length;
  return held < key.length ? `${alias} is joined on ${held} of its ${key.length} key columns. Check the join below: it can give more rows than it should.` : null;
}

export function parseKey(text: string): string[] {
  return text.split(/[,\s]+/).map((s) => s.trim()).filter(Boolean);
}

// Multi-step models (D115) ------------------------------------------------------------------------

export const STEP_TYPES: { type: StepType; label: string; hint: string }[] = [
  { type: "latest_per_key", label: "Latest per key", hint: "Keep one row per key, first by an order" },
  { type: "derive", label: "Derive", hint: "Add or replace columns, filter rows" },
  { type: "join", label: "Join", hint: "Join steps or inputs on key pairs, optionally within a date range" },
  { type: "pivot", label: "Pivot", hint: "One set of measures per listed value of a column" },
  { type: "aggregate", label: "Aggregate", hint: "Group by columns with measures, conditional or listed" },
  { type: "union", label: "Union", hint: "Stack steps with the same columns" },
  { type: "sql", label: "SQL", hint: "Any single SELECT over inputs and earlier steps" },
];

export const stepLabel = (t: StepType) => STEP_TYPES.find((s) => s.type === t)?.label ?? t;

const WARNING_TITLES: Record<string, string> = {
  fan_out: "Join multiplies rows",
  unmatched: "Unmatched rows",
  missing_columns: "Columns not loaded yet",
};

/** The heading for a build warning. missing_columns: an input's datalake does not have a spec column yet (D158). */
export const warningTitle = (kind: string) => WARNING_TITLES[kind] ?? kind;

/** Names a step at `index` can read: every input alias and every earlier step. */
export function stepSources(spec: ModelSpec, index: number): string[] {
  return [...spec.inputs.map((i) => i.alias), ...(spec.build.steps ?? []).slice(0, index).map((s) => s.name)];
}

/** What a step reads, by name (a SQL step: names that appear in its text). */
export function stepReads(spec: ModelSpec, step: ModelStep): string[] {
  const known = [...spec.inputs.map((i) => i.alias), ...(spec.build.steps ?? []).map((s) => s.name)];
  switch (step.type) {
    case "join":
      return [step.primary ?? "", ...(step.joins ?? []).map((j) => j.input)].filter(Boolean);
    case "union":
      return step.inputs ?? [];
    case "sql":
      return known.filter((n) => n !== step.name && new RegExp(`\\b${n}\\b`).test(step.sql ?? ""));
    default:
      return step.from ? [step.from] : [];
  }
}

function uniqueName(base: string, taken: string[]): string {
  let name = base;
  let n = 2;
  while (taken.includes(name)) name = `${base}_${n++}`;
  return name;
}

/** A new step of a type, reading the last step (or the first input), with a unique name. */
export function newStep(spec: ModelSpec, type: StepType): ModelStep {
  const steps = spec.build.steps ?? [];
  const taken = [...steps.map((s) => s.name), ...spec.inputs.map((i) => i.alias)];
  const last = steps.length ? steps[steps.length - 1].name : (spec.inputs[0]?.alias ?? "");
  const name = uniqueName(type === "latest_per_key" ? "latest" : type, taken);
  switch (type) {
    case "latest_per_key":
      return { name, type, from: last, partition_by: [...spec.key], order_by: [] };
    case "derive":
      return { name, type, from: last, columns: [{ name: "", expr: "" }] };
    case "join": {
      const other = [...spec.inputs.map((i) => i.alias), ...steps.map((s) => s.name)].find((n) => n !== last) ?? last;
      return { name, type, primary: last, joins: [{ input: other, how: "left", on: [{ left: "", right: "" }] }] };
    }
    case "pivot":
      return { name, type, from: last, group_by: [], pivot_column: "", values: { "": "" }, measures: [{ name: "", expr: "" }] };
    case "aggregate":
      return { name, type, from: last, group_by: [], measures: [{ name: "", expr: "COUNT(*)" }] };
    case "union":
      return { name, type, inputs: [last, last] };
    default:
      return { name, type, sql: `SELECT *\nFROM ${last}` };
  }
}

/** Turn a mapping or SQL model into a multi-step model: its SQL becomes the first step. A model with no build yet
 *  starts with no step, so the person chooses the kind of the first one (D228). */
export function toSteps(spec: ModelSpec): ModelSpec {
  if (spec.build.mode === "steps") return spec;
  if (!hasBuild(spec)) return { ...spec, build: { mode: "steps", steps: [], output: null, mapping: null, sql: null } };
  const sql = toSql(spec).build.sql?.trim() || `SELECT *\nFROM ${spec.inputs[0]?.alias ?? ""}`;
  const name = uniqueName("result", spec.inputs.map((i) => i.alias));
  return { ...spec, build: { mode: "steps", steps: [{ name, type: "sql", sql }], output: name, mapping: null, sql: null } };
}

export function addStep(spec: ModelSpec, step: ModelStep): ModelSpec {
  const steps = [...(spec.build.steps ?? []), step];
  return { ...spec, build: { ...spec.build, steps, output: step.name } };
}

export function updateStep(spec: ModelSpec, index: number, step: ModelStep): ModelSpec {
  const steps = spec.build.steps ?? [];
  const old = steps[index];
  const rename = (n: string | undefined) => (old && n === old.name ? step.name : n);
  const next = steps.map((s, i) => {
    if (i === index) return step;
    if (!old || old.name === step.name) return s;
    return {
      ...s,
      from: rename(s.from),
      primary: rename(s.primary),
      inputs: s.inputs?.map((n) => rename(n) ?? n),
      joins: s.joins?.map((j) => ({ ...j, input: rename(j.input) ?? j.input })),
      ...(s.hints?.broadcast ? { hints: { ...s.hints, broadcast: s.hints.broadcast.map((n) => rename(n) ?? n) } } : {}),
    };
  });
  const output = spec.build.output === old?.name ? step.name : spec.build.output;
  return { ...spec, build: { ...spec.build, steps: next, output } };
}

export function removeStep(spec: ModelSpec, index: number): ModelSpec {
  const steps = (spec.build.steps ?? []).filter((_, i) => i !== index);
  const removed = spec.build.steps?.[index]?.name;
  const output = spec.build.output === removed ? (steps[steps.length - 1]?.name ?? null) : spec.build.output;
  return { ...spec, build: { ...spec.build, steps, output } };
}

/** Move a step up or down, never above a step it reads. Returns the spec unchanged when it cannot move. */
export function moveStep(spec: ModelSpec, index: number, by: -1 | 1): ModelSpec {
  const steps = [...(spec.build.steps ?? [])];
  const j = index + by;
  if (j < 0 || j >= steps.length) return spec;
  const [a, b] = by === -1 ? [steps[j], steps[index]] : [steps[index], steps[j]];
  if (stepReads(spec, b).includes(a.name)) return spec;
  [steps[index], steps[j]] = [steps[j], steps[index]];
  return { ...spec, build: { ...spec.build, steps } };
}

export const splitList = (text: string) => text.split(",").map((s) => s.trim()).filter(Boolean);

export const DEFAULT_LOAD: ModelLoad = { pattern: "merge", change_detection: "record_hash", when_no_rows: "skip", delete_missing: false, publish: "wap" };

/** Read a model live, or its saved table (D211). A live mart builds all its rows, removes the ones that are gone, and by
 * default runs after each load. */
export function setRead(spec: ModelSpec, index: number, read: "current" | "live" | "history"): ModelSpec {
  const inputs = spec.inputs.map((i, n) => (n === index ? { ...i, read } : i));
  if (inputs.some((i) => i.read === "live")) {
    const load: ModelLoad = { ...DEFAULT_LOAD, ...spec.load, pattern: "merge", delete_missing: true, rebuild: "all", full_every: null };
    return { ...spec, inputs, load: { ...load, run_after_load: spec.load?.run_after_load ?? true, when_no_rows: "succeed_empty" } };
  }
  return { ...spec, inputs, load: spec.load ? { ...spec.load, run_after_load: false } : spec.load };
}

// Old versions of a row (D214) ---------------------------------------------------------------------

export const keepsHistory = (spec: ModelSpec): boolean => spec.history === "scd2";

/** Keep old versions, or not. They need a merge that finds the version a row replaces. `daily`: columns with another value in
 *  each run, which would start a version of every row. */
export function setHistory(spec: ModelSpec, on: boolean, daily: string[] = []): ModelSpec {
  if (!on) return { ...spec, history: "scd1", versions: null };
  const load: ModelLoad = { ...DEFAULT_LOAD, delete_missing: true, ...spec.load, pattern: "merge", change_detection: "record_hash" };
  return setVersions({ ...spec, history: "scd2", load }, daily.length && !spec.versions ? { not_for: daily } : {});
}

export function setVersions(spec: ModelSpec, change: NonNullable<ModelSpec["versions"]>): ModelSpec {
  const next = { ...spec.versions, ...change };
  const kept = {
    ...(next.starts && next.starts !== "run" ? { starts: next.starts } : {}),
    ...(next.not_for?.length ? { not_for: next.not_for } : {}),
    ...(next.new_logic === "new_version" ? { new_logic: next.new_logic } : {}),
  };
  return { ...spec, versions: Object.keys(kept).length ? kept : null };
}

/** A gold master keeps no history, a transaction master always does, and a component master has the choice: off at first.
 *  `kept`: the saved model keeps history, which a component master can go on with. */
export function setMasterType(spec: ModelSpec, type: ModelSpec["master_type"], kept = false): ModelSpec {
  const next = { ...spec, master_type: type ?? null };
  if (type === "transaction") return setHistory(next, true);
  return type === "component" && (kept || spec.master_type !== "transaction") ? next : setHistory(next, false);
}

/** Another layer: only a master has a type, and a mart keeps no history. A new base table keeps it as standard. */
export function setLayer(spec: ModelSpec, layer: ModelSpec["layer"], isNew = false): ModelSpec {
  const next = { ...spec, layer, master_type: layer === "master" ? spec.master_type : null };
  if (isNew && layer === "base") return setHistory(next, true);
  return keepsHistory(spec) && layer !== spec.layer ? setHistory(next, false) : next;
}

// Surrogate keys and links (D216) -------------------------------------------------------------------

/** A model without the links that have no column yet. They build nothing, and a preview must still give the columns to choose from. */
export function withoutOpenLinks(spec: ModelSpec): ModelSpec {
  const open = (k: ModelLink) => !k.column || Object.values(k.on).some((c) => !c);
  return spec.links?.some(open) ? { ...spec, links: spec.links.filter((k) => !open(k)) } : spec;
}

/** A model without the inputs that PRISM adds by itself for a link to a version. The form does not show them, and a save adds
 *  them again. An input that the SQL reads stays. */
export function withoutLinkInputs(spec: ModelSpec): ModelSpec {
  const own = (i: ModelInput) => i.read !== "history" || !!i.filter?.trim() || !new RegExp(`^${i.ref}_history(_\\d+)?$`).test(i.alias) || !spec.links?.some((k) => k.model === i.ref)
    || new RegExp(`\\b${i.alias}\\b`).test(JSON.stringify(spec.build));
  return spec.inputs.every(own) ? spec : { ...spec, inputs: spec.inputs.filter(own) };
}

export const setLink = (spec: ModelSpec, index: number, change: Partial<ModelLink>): ModelSpec =>
  ({ ...spec, links: (spec.links ?? []).map((k, i) => (i === index ? { ...k, ...change } : k)) });

/** A new link with what PRISM proposes. A second link to the same model gets another name. */
export function addLink(spec: ModelSpec, to: LinkOptions["models"][number]): ModelSpec {
  const taken = [spec.surrogate_key, ...(spec.links ?? []).map((k) => k.column)];
  let column = to.surrogate_key ?? "";
  for (let n = 2; taken.includes(column); n++) column = `${to.surrogate_key}_${n}`;
  return { ...spec, links: [...(spec.links ?? []), { model: to.model, column, on: to.on }] };
}

// Code lists (D218) ---------------------------------------------------------------------------------

export const setCode = (spec: ModelSpec, index: number, change: Partial<CodeColumn>): ModelSpec =>
  ({ ...spec, codes: (spec.codes ?? []).map((c, i) => (i === index ? { ...c, ...change } : c)) });

/** A new column from a code list, with the name of the list. `columns`: the ones that the model has now. */
export function addCode(spec: ModelSpec, list: string, systems: string[], columns: string[]): ModelSpec {
  const taken = [...columns, ...(spec.codes ?? []).map((c) => c.column)];
  let column = list;
  for (let n = 2; taken.includes(column); n++) column = `${list}_${n}`;
  return { ...spec, codes: [...(spec.codes ?? []), { column, list, system: systems.length === 1 ? systems[0]! : "", from_column: "" }] };
}

// Only the changed rows (D192) ---------------------------------------------------------------------

export type ChangeWhen = "touched" | "all" | "ignore";

export const setInput = (spec: ModelSpec, index: number, input: ModelInput): ModelSpec =>
  ({ ...spec, inputs: spec.inputs.map((i, n) => (n === index ? input : i)) });

/** The model without `rebuild: changed` and what only that setting uses. */
export const buildAllRows = (spec: ModelSpec): ModelSpec => ({
  ...spec,
  load: spec.load && { ...spec.load, rebuild: "all", full_every: null },
  inputs: spec.inputs.map((i) => ({ ...i, touches: null, on_change: "build" })),
});

/** The model for a load that does not merge: neither only the changed rows nor table format 3 goes with it (D192, D198). */
export const withoutMerge = (spec: ModelSpec): ModelSpec => {
  const next = spec.load?.rebuild === "changed" ? buildAllRows(spec) : spec;
  return next.load?.table_format === 3 ? { ...next, load: { ...next.load, table_format: 2 } } : next;
};

/** What a run does when this input changes. An empty text still counts as "touched": the person is writing it. */
export const changeWhen = (i: ModelInput): ChangeWhen =>
  i.on_change === "ignore" ? "ignore" : i.touches != null ? "touched" : "all";

export const setWhen = (i: ModelInput, when: ChangeWhen, proposed: ModelInput["touches"]): ModelInput =>
  ({ ...i, on_change: when === "ignore" ? "ignore" : "build", touches: when === "touched" ? (i.touches ?? proposed ?? "") : null });

export const touchesSql = (alias: string, touches: Record<string, string>): string =>
  `SELECT DISTINCT ${Object.entries(touches).map(([key, column]) => (key === column ? column : `${column} AS ${key}`)).join(", ")} FROM ${alias}`;

export function sameTouches(a: ModelInput["touches"], b: ModelInput["touches"]): boolean {
  const text = (t: ModelInput["touches"]) => (typeof t === "string" ? t.replace(/\s+/g, " ").trim() : JSON.stringify(Object.entries(t ?? {}).sort()));
  return text(a) === text(b);
}

/** How a step keeps its rows (D156); the older checkpoint flag reads as a work table. */
export function stepKeep(step: ModelStep): StepKeep {
  return step.keep && step.keep !== "none" ? step.keep : step.checkpoint ? "table" : "none";
}

/** Set how a step keeps its rows: storage only stays for persist, and the older checkpoint flag is folded in. */
export function setKeep(step: ModelStep, keep: StepKeep): ModelStep {
  const next: ModelStep = { ...step, keep, checkpoint: false };
  next.storage = keep === "persist" ? (step.storage ?? null) : null;
  return next;
}

/** Change a step's hints; hints that are all empty are dropped. */
export function setHints(step: ModelStep, patch: Partial<StepHints>): ModelStep {
  const hints: StepHints = { ...(step.hints ?? {}), ...patch };
  const empty = !(hints.broadcast?.length) && !hints.repartition && hints.coalesce == null;
  return { ...step, hints: empty ? null : hints };
}

// Checks that no longer fit (D201) -----------------------------------------------------------------

type CheckOf = Pick<ModelTestResult, "kind" | "name">;

/** The columns a check uses that do not exist, in the table or in an input. */
export const goneColumns = (t: ModelTestResult) => [...(t.missing_columns ?? []), ...(t.missing_inputs ?? [])];

/** The checks that use columns that do not exist. */
export const outOfDate = (tests: ModelTestResult[]) => tests.filter((t) => t.kind !== "generated" && goneColumns(t).length > 0);

export type RemovedChecks = Pick<ModelSpec["tests"], "business"> & { examples: ModelExample[] };

const isOneOf = (checks: CheckOf[], kind: CheckOf["kind"]) => (c: { name: string }) => checks.some((x) => x.kind === kind && x.name === c.name);

/** Take rules and worked examples off the model. `removed` holds them, so that Undo can put them back. */
export function removeChecks(spec: ModelSpec, checks: CheckOf[]): { spec: ModelSpec; removed: RemovedChecks } {
  const { business, examples } = spec.tests;
  const [oldRule, oldExample] = [isOneOf(checks, "business"), isOneOf(checks, "example")];
  return {
    spec: { ...spec, tests: { ...spec.tests, business: business.filter((r) => !oldRule(r)), ...(examples && { examples: examples.filter((e) => !oldExample(e)) }) } },
    removed: { business: business.filter(oldRule), examples: (examples ?? []).filter(oldExample) },
  };
}

/** Add checks at the end of a list. Names must stay unique, so one whose name is taken by now gets a new name. */
function addBack<T extends { name: string }>(now: T[], old: T[]): T[] {
  return old.reduce((list, check) => {
    if (list.some((c) => JSON.stringify(c) === JSON.stringify(check))) return list;
    let name = check.name;
    for (let n = 2; list.some((c) => c.name === name); n++) name = `${check.name}_${n}`;
    return [...list, { ...check, name }];
  }, now);
}

/** Put removed checks back. What was changed in between stays. */
export function putBackChecks(spec: ModelSpec, removed: RemovedChecks): ModelSpec {
  const { business, examples } = spec.tests;
  return {
    ...spec,
    tests: { ...spec.tests, business: addBack(business, removed.business), ...(removed.examples.length > 0 && { examples: addBack(examples ?? [], removed.examples) }) },
  };
}

/** One change of the checks, for Undo: the checks that were removed, and the ones the agent rewrote (D202). */
export type CheckChange = { removed: RemovedChecks; rewritten: CheckRewrite[] };

/** What a person can change in a check by hand. */
const content = (c: ModelRule | ModelExample) =>
  JSON.stringify("rule" in c ? [c.rule, c.status, c.description ?? ""] : [c.expect, c.inputs, c.description ?? ""]);
const isCheck = (item: CheckRewrite, side: "before" | "after") => {
  const check = item[side];
  return (c: ModelRule | ModelExample) => !!check && c.name === check.name && content(c) === content(check);
};

/** The rewrites whose old check is still in the model as the agent read it. */
export const stillOld = (spec: ModelSpec, items: CheckRewrite[]) =>
  items.filter((i) => (i.kind === "business" ? spec.tests.business : (spec.tests.examples ?? [])).some(isCheck(i, "before")));

function swap(spec: ModelSpec, items: CheckRewrite[], from: "before" | "after", to: "before" | "after"): ModelSpec {
  const put = <T extends ModelRule | ModelExample>(kind: CheckRewrite["kind"], list: T[]): T[] =>
    list.map((c) => (items.find((i) => i.kind === kind && isCheck(i, from)(c))?.[to] as T | undefined) ?? c);
  const { business, examples } = spec.tests;
  return { ...spec, tests: { ...spec.tests, business: put("business", business), ...(examples && { examples: put("example", examples) }) } };
}

/** Put the picked rewrites in the model. One without a new check is removed. */
export function applyRewrites(spec: ModelSpec, picked: CheckRewrite[]): { spec: ModelSpec; undo: CheckChange } {
  const rewritten = picked.filter((i) => i.after);
  const less = removeChecks(swap(spec, rewritten, "before", "after"), picked.filter((i) => !i.after));
  return { spec: less.spec, undo: { removed: less.removed, rewritten } };
}

/** Take the changes back, the last one first. A rewritten check that a person changed since then stays. */
export const undoChecks = (spec: ModelSpec, changes: CheckChange[]) =>
  changes.reduceRight((now, c) => swap(putBackChecks(now, c.removed), c.rewritten, "after", "before"), spec);

/** "3 checks rewritten, 1 check removed", or null when there is nothing to undo. */
export function undoTitle(changes: CheckChange[]): string | null {
  const count = (of: (c: CheckChange) => number) => changes.reduce((n, c) => n + of(c), 0);
  const said = (n: number, what: string) => (n ? [`${n} ${n === 1 ? "check" : "checks"} ${what}`] : []);
  return [...said(count((c) => c.rewritten.length), "rewritten"), ...said(count((c) => c.removed.business.length + c.removed.examples.length), "removed")].join(", ") || null;
}
