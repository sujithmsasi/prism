// The Visual tab for a model written in SQL (D197). Core cuts the SQL into parts and writes each edit back into the same
// SQL, so the SQL and the Visual tab are two views of one text and opening one never changes the other.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Plus, Trash2, Wand2, X } from "lucide-react";
import { api, type ModelSpec, type SqlBlockView, type SqlCondition, type SqlEdit, type SqlPart } from "@/api";
import { SqlFlow, flowNodes, whatItDoes } from "@/components/SqlFlow";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label, NativeSelect, Textarea } from "@/components/ui/input";
import { plainError } from "@/format";
import { mappingNodes } from "./modelEdit";

type Commit = (edit: SqlEdit) => Promise<void>;

const partsKey = (domain: string, spec: ModelSpec) => ["sql-parts", domain, spec.build, spec.inputs, spec.params ?? []];

function useParts(domain: string, spec: ModelSpec) {
  return useQuery({
    queryKey: partsKey(domain, spec),
    queryFn: () => api.sqlParts(domain, { inputs: spec.inputs, build: spec.build, params: spec.params }),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: false,
  });
}

/** Text that is saved when the person leaves the box. What PRISM refuses stays in the box, with the reason. */
function EditText({ value, onCommit, label, readOnly, placeholder }: {
  value: string;
  onCommit: (text: string) => Promise<void>;
  label: string;
  readOnly: boolean;
  placeholder?: string;
}) {
  const [text, setText] = useState(value);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(value);
  latest.current = value;
  useEffect(() => {
    setText(value);
    setError(null);
  }, [value]);
  const save = async () => {
    if (text.trim() === value.trim()) return setError(null);
    try {
      await onCommit(text.trim());
      setError(null);
      setText(latest.current);
    } catch (e) {
      setError(plainError(e));
    }
  };
  return (
    <div className="min-w-0 flex-1">
      <Textarea
        value={text}
        onChange={(e) => setText(e.target.value.replace(/\n/g, " "))}
        onBlur={save}
        onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), e.currentTarget.blur())}
        rows={Math.min(5, Math.max(1, Math.ceil(text.length / 80)))}
        readOnly={readOnly}
        placeholder={placeholder}
        spellCheck={false}
        aria-label={label}
        aria-invalid={!!error}
        className="min-h-0 resize-none font-mono text-xs leading-5"
      />
      {error && <p className="mt-1 text-xs text-danger" role="alert">{error}</p>}
    </div>
  );
}

/** The conditions of a join, or the filters when `at` has no join. */
function Conditions({ items, label, add, at, commit, press, readOnly, busy, atLeastOne }: {
  items: SqlCondition[];
  label: string;
  add: string;
  at: { part: string; join?: number };
  commit: Commit;
  press: (edit: SqlEdit) => void;
  readOnly: boolean;
  busy: boolean;
  atLeastOne?: boolean;
}) {
  const [adding, setAdding] = useState(false);
  const put = (index: number, was: string, text: string, side?: "left" | "right") =>
    commit({ ...at, op: "set_condition", index, was: [was], text, ...(side && { side }) });
  return (
    <div className="space-y-1.5">
      {items.map((c, i) => (
        <div key={i} className="flex items-start gap-2 text-sm">
          <span className="w-7 shrink-0 pt-1.5 text-xs text-muted-foreground">{i ? "and" : ""}</span>
          {c.left != null && c.right != null ? (
            <>
              <EditText value={c.left} label={`${label} ${i + 1}, left side`} readOnly={readOnly} onCommit={(t) => put(i, c.left!, t, "left")} />
              <span className="pt-1">=</span>
              <EditText value={c.right} label={`${label} ${i + 1}, right side`} readOnly={readOnly} onCommit={(t) => put(i, c.right!, t, "right")} />
            </>
          ) : (
            <EditText value={c.text} label={`${label} ${i + 1}`} readOnly={readOnly} onCommit={(t) => put(i, c.text, t)} />
          )}
          {!readOnly && !(atLeastOne && items.length === 1) && (
            <Button size="icon" variant="ghost" disabled={busy} onClick={() => press({ ...at, op: "remove_condition", index: i, was: [c.text] })} aria-label={`Remove ${label.toLowerCase()} ${i + 1}`}><X /></Button>
          )}
        </div>
      ))}
      {adding && (
        <div className="flex items-start gap-2">
          <span className="w-7 shrink-0" />
          <EditText value="" label={`New ${label.toLowerCase()}`} readOnly={false} placeholder="amount > 0"
            onCommit={async (text) => { await commit({ ...at, op: "add_condition", text }); setAdding(false); }} />
          <Button size="icon" variant="ghost" onClick={() => setAdding(false)} aria-label={`Cancel new ${label.toLowerCase()}`}><X /></Button>
        </div>
      )}
      {!readOnly && !adding && <Button size="sm" variant="ghost" onClick={() => setAdding(true)}><Plus /> {add}</Button>}
    </div>
  );
}

const JOIN_LABEL: Record<string, string> = {
  left: "Keep all rows, even with no match (left join)",
  inner: "Keep only matching rows (inner join)",
  right: "Keep all rows of this table (right join)",
  full: "Keep all rows of both sides (full join)",
  cross: "Every row with every row (cross join)",
  semi: "Keep only rows that have a match, and take no columns (semi join)",
  anti: "Keep only rows that have no match (anti join)",
  asof: "Take the nearest earlier row (as of join)",
  natural: "Match on the columns with the same name (natural join)",
  positional: "Match row by row, in the order they come (positional join)",
  lateral: "Worked out again for each row (lateral join)",
};

const KIND: Record<SqlPart["columns"][number]["kind"], { label: string; tone: "muted" | "info" | "warn" }> = {
  copy: { label: "Same value", tone: "muted" },
  cast: { label: "New type", tone: "muted" },
  transform: { label: "Worked out", tone: "info" },
  aggregate: { label: "One for each group", tone: "info" },
  all: { label: "All columns", tone: "muted" },
};

const REST_LABEL: Record<string, string> = {
  distinct: "Removes repeated rows",
  group_by: "Puts rows together by",
  having: "Keeps only groups where",
  qualify: "Keeps only rows where",
  order: "Sorts by",
  limit: "Stops after this many rows:",
  offset: "Skips this many rows first:",
  names: "Names its columns:",
  other: "Also uses:",
};

function Rest({ items }: { items: SqlPart["rest"] }) {
  if (!items.length) return null;
  return (
    <div className="text-sm">
      <div className="font-medium">Also in this part</div>
      <ul className="mt-1 list-disc space-y-0.5 pl-5">
        {items.map((r, i) => <li key={i}>{REST_LABEL[r.what] ?? r.what} {r.text && <Mono className="text-xs">{r.text}</Mono>}</li>)}
      </ul>
      <p className="mt-1 text-xs text-muted-foreground">Change these in the SQL tab.</p>
    </div>
  );
}

function NewColumn({ onAdd }: { onAdd: (name: string, expr: string) => Promise<void> }) {
  const [name, setName] = useState("");
  const [expr, setExpr] = useState("");
  const [error, setError] = useState<string | null>(null);
  const add = async () => {
    try {
      await onAdd(name.trim(), expr.trim());
      setName("");
      setExpr("");
      setError(null);
    } catch (e) {
      setError(plainError(e));
    }
  };
  return (
    <div className="border-t p-2">
      <div className="grid grid-cols-[minmax(8rem,1fr)_minmax(0,2fr)_auto] items-start gap-2">
        <Textarea rows={1} value={name} onChange={(e) => setName(e.target.value.trim())} placeholder="new_column" aria-label="New column name" className="min-h-0 resize-none font-mono text-xs leading-5" />
        <Textarea rows={1} value={expr} onChange={(e) => setExpr(e.target.value)} placeholder="How it is worked out, for example a.amount * 100" aria-label="New column expression" className="min-h-0 resize-none font-mono text-xs leading-5" />
        <Button size="sm" variant="outline" onClick={add} disabled={!name || !expr.trim()}><Plus /> Add column</Button>
      </div>
      {error && <p className="mt-1 text-xs text-danger" role="alert">{error}</p>}
    </div>
  );
}

function PartPanel({ part, heading, isResult, spec, onKey, commit, press, readOnly, busy }: {
  part: SqlPart;
  heading?: ReactNode;
  isResult: boolean;
  spec: ModelSpec;
  onKey: (key: string[]) => void;
  commit: Commit;
  press: (edit: SqlEdit) => void;
  readOnly: boolean;
  busy: boolean;
}) {
  const at = { part: part.id };
  const called = (s: { name: string; alias: string }) => (s.alias && s.alias !== s.name ? `${s.name} (called ${s.alias} here)` : s.name);
  return (
    <div className="space-y-4">
      {heading}
      {part.from && <div className="text-sm"><span className="text-muted-foreground">Starts from</span> <Mono className="font-medium">{called(part.from)}</Mono></div>}
      {part.joins.length > 0 && (
        <div className="space-y-2">
          <div className="text-sm font-medium">Joins ({part.joins.length})</div>
          {part.joins.map((j, i) => (
            <div key={i} className="space-y-2 rounded-lg border p-3">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Mono className="font-medium">{called(j)}</Mono>
                {["left", "inner", "right", "full"].includes(j.how) && !readOnly ? (
                  <NativeSelect value={j.how} disabled={busy} onChange={(e) => press({ ...at, op: "set_join", index: i, was: [j.alias, j.how], how: e.target.value as "left" | "inner" })} className="h-8 w-96 max-w-full" aria-label={`Join type for ${j.alias}`}>
                    {["left", "inner", ...(["left", "inner"].includes(j.how) ? [] : [j.how])].map((h) => <option key={h} value={h}>{JOIN_LABEL[h]}</option>)}
                  </NativeSelect>
                ) : <span className="text-muted-foreground">{JOIN_LABEL[j.how] ?? j.how}</span>}
              </div>
              {j.using.length > 0 && <div className="text-sm">Same <Mono>{j.using.join(", ")}</Mono> on both sides</div>}
              {j.on.length > 0 && (
                <Conditions items={j.on} label={`Join condition for ${j.alias}`} add="Condition" atLeastOne
                  at={{ ...at, join: i }} commit={commit} press={press} readOnly={readOnly} busy={busy} />
              )}
            </div>
          ))}
        </div>
      )}
      {(part.filters.length > 0 || !readOnly) && (
        <div className="space-y-2">
          <div className="text-sm font-medium">Filters ({part.filters.length})</div>
          {part.filters.length === 0 && <p className="text-xs text-muted-foreground">No filter: every row is kept.</p>}
          <Conditions items={part.filters.map(({ text }) => ({ text }))} label="Filter" add="Filter"
            at={at} commit={commit} press={press} readOnly={readOnly} busy={busy} />
        </div>
      )}
      <Rest items={part.rest} />
      <div className="space-y-2">
        <div className="text-sm font-medium">Columns ({part.columns.length})</div>
        <div className="rounded-lg border">
          <div className="max-h-[32rem] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 z-10 bg-muted text-xs text-muted-foreground">
                <tr>
                  {isResult && <th className="px-2 py-1.5 text-left font-medium">Key</th>}
                  <th className="w-1/4 px-2 py-1.5 text-left font-medium">Name</th>
                  <th className="px-2 py-1.5 text-left font-medium">Expression</th>
                  <th className="px-2 py-1.5 text-left font-medium">Value</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {part.columns.map((c, i) => (
                  <tr key={i} className="border-t align-top">
                    {isResult && (
                      <td className="px-2 py-2">
                        {c.name && (
                          <input type="checkbox" checked={spec.key.includes(c.name)} disabled={readOnly} aria-label={`${c.name} is a key column`}
                            onChange={(e) => onKey(e.target.checked ? [...spec.key, c.name!] : spec.key.filter((k) => k !== c.name))} />
                        )}
                      </td>
                    )}
                    <td className="px-2 py-1">
                      {c.kind === "all" ? <span className="block py-1.5 text-xs text-muted-foreground">Same names</span> : (
                        <EditText value={c.name ?? ""} label={`Name of column ${i + 1}`} readOnly={readOnly} onCommit={(name) => commit({ ...at, op: "set_column", index: i, was: [c.name], name })} />
                      )}
                    </td>
                    <td className="px-2 py-1">
                      {c.kind === "all" ? <Mono className="block py-1.5 text-xs">{c.expr}</Mono> : (
                        <EditText value={c.expr} label={`Expression of ${c.name ?? `column ${i + 1}`}`} readOnly={readOnly} onCommit={(expr) => commit({ ...at, op: "set_column", index: i, was: [c.expr], expr })} />
                      )}
                    </td>
                    <td className="whitespace-nowrap px-2 py-1.5"><Badge tone={KIND[c.kind].tone}>{KIND[c.kind].label}</Badge></td>
                    <td className="px-1 py-1">
                      {!readOnly && <Button size="icon" variant="ghost" disabled={busy} onClick={() => press({ ...at, op: "remove_column", index: i, was: [c.name, c.expr] })} aria-label={`Remove column ${c.name ?? c.expr}`}><Trash2 /></Button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!readOnly && <NewColumn onAdd={(name, expr) => commit({ ...at, op: "add_column", name, expr })} />}
        </div>
      </div>
    </div>
  );
}

function BlockPanel({ block, title, ...rest }: { block: SqlBlockView; title: string; spec: ModelSpec; onKey: (key: string[]) => void; commit: Commit; press: (edit: SqlEdit) => void; readOnly: boolean; busy: boolean }) {
  return (
    <section className="space-y-4 rounded-lg border p-4" aria-label={`Part ${title}`}>
      <div>
        <Mono className="text-sm font-semibold">{title}</Mono>
        <div className="text-xs text-muted-foreground">{whatItDoes(block)}</div>
      </div>
      {block.parts.map((p, i) => (
        <PartPanel key={p.id} part={p} isResult={block.id === "result" && i === 0} {...rest}
          heading={block.parts.length > 1 && (
            <div className="border-t pt-3 text-sm font-medium">
              Part {i + 1} of {block.parts.length} {i > 0 && <Badge tone="muted">{block.stacked_by[i - 1]}</Badge>}
            </div>
          )} />
      ))}
      <Rest items={block.rest} />
    </section>
  );
}

const LEGEND = "Rows go from left to right. A dashed line means the table is only looked up in a condition or an expression.";

/** The picture of a visual mapping, above its form (D226). It is drawn from the mapping, so it is there at once. A
 *  line pulled from one input to another asks for a join. `says` is the answer of the page: why not, or what to check. */
export function ModelFlow({ spec, says, onLink }: { spec: ModelSpec; says: { text: string; bad: boolean } | null; onLink: (from: string, to: string) => void }) {
  const nodes = useMemo(() => mappingNodes(spec), [spec]);
  if (!spec.inputs.length || !nodes.length) return null;
  return (
    <div className="space-y-1.5">
      <div className="text-sm font-medium">Flow</div>
      <SqlFlow nodes={nodes} label="Flow of the model" onLink={onLink} />
      {says && <p className={says.bad ? "text-xs text-danger" : "text-xs text-warning"} role={says.bad ? "alert" : "status"}>{says.text}</p>}
      <p className="text-xs text-muted-foreground">Rows go from left to right. To join two inputs, pull a line from the dot of one to the other. A box can be moved to make room.</p>
    </div>
  );
}

export function SqlVisual({ domain, spec, latest, setSpec, onEdit, columnsOf, onSuggest, suggesting }: {
  domain: string;
  spec: ModelSpec;
  latest: () => ModelSpec; // the model at this moment, also when this tab is closed or not drawn again yet
  setSpec: (s: ModelSpec) => void;
  onEdit: (edit: Promise<unknown>) => void; // an edit is on its way: a save waits for it
  columnsOf: (ref: string) => string[];
  onSuggest: () => void;
  suggesting: boolean;
}) {
  const qc = useQueryClient();
  const parts = useParts(domain, spec);
  const [selected, setSelected] = useState("result");
  const [refused, setRefused] = useState<string | null>(null);
  const [waiting, setWaiting] = useState(0);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const readOnly = spec.build.mode !== "sql";

  // Edits go one after another, each on the SQL that the one before it gave.
  const commit: Commit = (edit) => {
    const made = queue.current.then(async () => {
      const sent = latest();
      const got = await api.sqlParts(domain, { inputs: sent.inputs, build: sent.build, params: sent.params }, edit);
      const now = latest();
      if (now.build !== sent.build) throw new Error("The model changed while this was being saved. Look at it again, then make your change.");
      const old = edit.part === "result@0" && (edit.op === "remove_column" || edit.op === "set_column" && edit.name) ? edit.was[0] : null;
      const key = edit.op === "set_column" ? now.key.map((k) => (k === old ? edit.name! : k)) : now.key.filter((k) => k !== old);
      const next: ModelSpec = { ...now, key: old ? key : now.key, build: { mode: "sql", sql: got.sql, mapping: null } };
      qc.setQueryData(partsKey(domain, next), got);
      setSpec(next);
      setRefused(null);
    });
    setWaiting((n) => n + 1);
    queue.current = made.catch(() => undefined).then(() => setWaiting((n) => n - 1));
    onEdit(queue.current);
    return made;
  };
  // A button has no place of its own for a message, so what is refused shows under the diagram.
  const press = (edit: SqlEdit) => void commit(edit).catch((e) => setRefused(plainError(e)));

  const again = !readOnly && (
    <Button variant="outline" size="sm" onClick={onSuggest} disabled={suggesting || !spec.inputs.length} title="Makes a new mapping from the inputs. Your SQL is kept.">
      <Wand2 /> {suggesting ? "Suggesting…" : "Start again from the inputs"}
    </Button>
  );
  const data = parts.data;
  if (!data) return parts.error ? <ErrorState error={parts.error} /> : <p className="text-sm text-muted-foreground">Reading the SQL…</p>;
  if (data.problem || !data.blocks.length) {
    return (
      <Callout tone={data.problem ? "warn" : "info"} icon={<AlertTriangle />} title={data.problem ? "This SQL cannot be drawn" : "There is no SQL yet"} action={again}>
        {data.problem ?? "Write it in the SQL tab, or ask the agent. Then the flow, joins, filters and columns show here."}
      </Callout>
    );
  }
  const block = data.blocks.find((b) => b.id === selected);
  const input = spec.inputs.find((i) => `input:${i.alias}` === selected);
  const shown = block ?? (input ? undefined : data.blocks[data.blocks.length - 1]);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          {readOnly ? "This is how your steps run. Change them in the Steps tab." : "This is read from your SQL. Click a box to see and change it. Each change goes into the SQL."}
        </p>
        {again}
      </div>
      <SqlFlow nodes={flowNodes(spec.inputs, data.blocks, spec.model)} selected={shown?.id ?? selected} onSelect={(id) => { setSelected(id); setRefused(null); }} />
      <p className="text-xs text-muted-foreground">{LEGEND}</p>
      {refused && <Callout tone="bad" icon={<AlertTriangle />} title="This change was not made">{refused}</Callout>}
      {data.build_error && <Callout tone="warn" icon={<AlertTriangle />} title="This SQL does not build yet">{data.build_error}</Callout>}
      {shown && (
        <BlockPanel key={shown.id} block={shown} title={shown.id === "result" ? spec.model || "Result" : shown.name} spec={spec} readOnly={readOnly} busy={waiting > 0}
          commit={commit} press={press} onKey={(key) => setSpec({ ...latest(), key })} />
      )}
      {input && !shown && (
        <section className="space-y-2 rounded-lg border p-4" aria-label={`Input ${input.alias}`}>
          <Mono className="text-sm font-semibold">{input.alias}</Mono>
          <div className="text-xs text-muted-foreground">Input table {input.ref} · {columnsOf(input.ref).length} columns</div>
          {input.filter && <div className="text-sm"><Label>Only rows where</Label> <Mono className="text-xs">{input.filter}</Mono></div>}
          <div className="flex flex-wrap gap-1.5">
            {columnsOf(input.ref).map((c) => <Mono key={c} className="rounded border bg-muted/50 px-1.5 py-0.5 text-xs">{c}</Mono>)}
          </div>
        </section>
      )}
    </div>
  );
}
