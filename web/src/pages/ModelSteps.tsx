// The Steps tab of the model designer (D94, D115): a multi-step model as a list of typed steps, a form per step,
// row counts and a sample per step from Verify, parameters and the declared load. Core compiles and runs everything.
import { useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Braces,
  Database,
  FlaskConical,
  Gauge,
  GitMerge,
  Layers,
  ListFilter,
  Plus,
  Sigma,
  Star,
  Table2,
  Trash2,
  Workflow,
  X,
} from "lucide-react";
import type { ColumnExpr, ModelLoad, ModelParam, ModelPreview, ModelSpec, ModelStep, StepKeep, StepMeasure, StepType } from "@/api";
import { DataTable } from "@/components/DataTable";
import { RunAfterLoad } from "@/components/LiveMart";
import { Callout, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { hasBuild,
  DEFAULT_LOAD,
  STEP_TYPES,
  addStep,
  withoutMerge,
  moveStep,
  newStep,
  removeStep,
  setHints,
  setKeep,
  splitList,
  stepKeep,
  stepLabel,
  stepReads,
  stepSources,
  toSteps,
  updateStep,
  warningTitle,
  keepsHistory,
} from "./modelEdit";

const STEP_ICON: Record<StepType, ReactNode> = {
  latest_per_key: <ListFilter className="size-4" />,
  derive: <Braces className="size-4" />,
  join: <GitMerge className="size-4" />,
  pivot: <Table2 className="size-4" />,
  aggregate: <Sigma className="size-4" />,
  union: <Layers className="size-4" />,
  sql: <Database className="size-4" />,
};

function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div>
      <Label>{label}</Label>
      <div className="mt-1">{children}</div>
      {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

function SourceSelect({ value, sources, onChange, label }: { value: string; sources: string[]; onChange: (v: string) => void; label: string }) {
  return (
    <NativeSelect value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} className="font-mono text-xs">
      {!sources.includes(value) && <option value={value}>{value || "choose…"}</option>}
      {sources.map((s) => <option key={s} value={s}>{s}</option>)}
    </NativeSelect>
  );
}

function ListText({ value, onChange, label, placeholder }: { value: string[]; onChange: (v: string[]) => void; label: string; placeholder?: string }) {
  const [text, setText] = useState(value.join(", "));
  return (
    <Input
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => onChange(splitList(text))}
      aria-label={label}
      placeholder={placeholder}
      className="font-mono text-xs"
    />
  );
}

function ColumnsEditor({ columns, onChange, label, nameHint }: { columns: ColumnExpr[]; onChange: (c: ColumnExpr[]) => void; label: string; nameHint?: string }) {
  const set = (i: number, patch: Partial<ColumnExpr>) => onChange(columns.map((c, j) => (j === i ? { ...c, ...patch } : c)));
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <div className="text-sm font-medium">{label}</div>
        <Button size="sm" variant="ghost" onClick={() => onChange([...columns, { name: "", expr: "" }])}><Plus /> Column</Button>
      </div>
      {columns.length === 0 && nameHint && <p className="text-xs text-muted-foreground">{nameHint}</p>}
      {columns.map((c, i) => (
        <div key={i} className="grid grid-cols-[minmax(8rem,1fr)_minmax(0,2fr)_auto] items-center gap-2">
          <Input value={c.name} onChange={(e) => set(i, { name: e.target.value })} placeholder="column_name" aria-label="Column name" className="font-mono text-xs" />
          <Input value={c.expr} onChange={(e) => set(i, { expr: e.target.value })} placeholder="SQL expression" aria-label="Column expression" className="font-mono text-xs" />
          <Button size="icon" variant="ghost" onClick={() => onChange(columns.filter((_, j) => j !== i))} aria-label="Remove column"><X /></Button>
        </div>
      ))}
    </div>
  );
}

function MeasuresEditor({ measures, onChange, allowWhere }: { measures: StepMeasure[]; onChange: (m: StepMeasure[]) => void; allowWhere: boolean }) {
  const set = (i: number, patch: Partial<StepMeasure>) => onChange(measures.map((m, j) => (j === i ? { ...m, ...patch } : m)));
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <div className="text-sm font-medium">Measures</div>
        <Button size="sm" variant="ghost" onClick={() => onChange([...measures, { name: "", expr: "" }])}><Plus /> Measure</Button>
      </div>
      {measures.map((m, i) => {
        const listed = m.list_distinct != null;
        return (
          <div key={i} className="grid grid-cols-[minmax(7rem,1fr)_8rem_minmax(0,2fr)_auto] items-center gap-2 rounded-md border p-2">
            <Input value={m.name} onChange={(e) => set(i, { name: e.target.value })} placeholder="measure_name" aria-label="Measure name" className="font-mono text-xs" />
            <NativeSelect
              value={listed ? "list" : "expr"}
              onChange={(e) => set(i, e.target.value === "list" ? { list_distinct: m.expr ?? "", expr: null } : { expr: m.list_distinct ?? "", list_distinct: null })}
              aria-label="Measure kind"
              className="h-9 text-xs"
            >
              <option value="expr">Aggregate</option>
              <option value="list">Distinct list</option>
            </NativeSelect>
            <Input
              value={(listed ? m.list_distinct : m.expr) ?? ""}
              onChange={(e) => set(i, listed ? { list_distinct: e.target.value } : { expr: e.target.value })}
              placeholder={listed ? "column whose values are listed" : "SUM(amount)"}
              aria-label="Measure expression"
              className="font-mono text-xs"
            />
            <Button size="icon" variant="ghost" onClick={() => onChange(measures.filter((_, j) => j !== i))} aria-label="Remove measure"><X /></Button>
            {allowWhere && (
              <Input
                value={m.where ?? ""}
                onChange={(e) => set(i, { where: e.target.value || null })}
                placeholder="only where… (optional condition)"
                aria-label="Measure condition"
                className="col-span-4 font-mono text-xs"
              />
            )}
          </div>
        );
      })}
    </div>
  );
}

function StepForm({ spec, index, step, onChange }: { spec: ModelSpec; index: number; step: ModelStep; onChange: (s: ModelStep) => void }) {
  const sources = stepSources(spec, index);
  const set = (patch: Partial<ModelStep>) => onChange({ ...step, ...patch });
  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <Field label="Step name (its view name in later steps)">
          <Input value={step.name} onChange={(e) => set({ name: e.target.value })} aria-label="Step name" className="font-mono" />
        </Field>
        <Field label="Description">
          <Input value={step.description ?? ""} onChange={(e) => set({ description: e.target.value || null })} aria-label="Step description" />
        </Field>
      </div>

      {step.type === "latest_per_key" && (
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="Read from"><SourceSelect value={step.from ?? ""} sources={sources} onChange={(v) => set({ from: v })} label="Read from" /></Field>
          <Field label="Filter (optional)">
            <Input value={step.filter ?? ""} onChange={(e) => set({ filter: e.target.value || null })} aria-label="Filter" className="font-mono text-xs" placeholder="status <> 'deleted'" />
          </Field>
          <Field label="Key (one row per)" hint="Comma separated columns">
            <ListText value={step.partition_by ?? []} onChange={(v) => set({ partition_by: v })} label="Partition by" placeholder="account_id" />
          </Field>
          <Field label="Keep the first row by" hint="Comma separated, for example updated_at DESC">
            <ListText value={step.order_by ?? []} onChange={(v) => set({ order_by: v })} label="Order by" placeholder="updated_at DESC" />
          </Field>
        </div>
      )}

      {step.type === "derive" && (
        <div className="space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            <Field label="Read from"><SourceSelect value={step.from ?? ""} sources={sources} onChange={(v) => set({ from: v })} label="Read from" /></Field>
            <Field label="Drop columns (optional)"><ListText value={step.drop ?? []} onChange={(v) => set({ drop: v })} label="Drop columns" /></Field>
          </div>
          <ColumnsEditor columns={step.columns ?? []} onChange={(c) => set({ columns: c })} label="Columns added or replaced" />
          <Field label="Filters (one SQL condition per line)">
            <Textarea value={(step.filters ?? []).join("\n")} onChange={(e) => set({ filters: e.target.value.split("\n").filter((l) => l.trim()) })} aria-label="Filters" className="font-mono text-xs" />
          </Field>
        </div>
      )}

      {step.type === "join" && (
        <div className="space-y-3">
          <Field label="Primary (one output row per row of this input)"><SourceSelect value={step.primary ?? ""} sources={sources} onChange={(v) => set({ primary: v })} label="Primary" /></Field>
          {(step.joins ?? []).map((j, ji) => {
            const setJoin = (patch: Partial<typeof j>) => set({ joins: (step.joins ?? []).map((x, k) => (k === ji ? { ...x, ...patch } : x)) });
            return (
              <div key={ji} className="space-y-2 rounded-lg border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <NativeSelect value={j.how} onChange={(e) => setJoin({ how: e.target.value as "left" | "inner" })} className="h-8 w-96 max-w-full" aria-label="Join type">
                    <option value="left">Keep all rows, even with no match (left join)</option>
                    <option value="inner">Keep only matching rows (inner join)</option>
                  </NativeSelect>
                  <div className="w-56"><SourceSelect value={j.input} sources={sources} onChange={(v) => setJoin({ input: v })} label="Joined step or input" /></div>
                  <Button size="icon" variant="ghost" className="ml-auto" onClick={() => set({ joins: (step.joins ?? []).filter((_, k) => k !== ji) })} aria-label="Remove join"><Trash2 /></Button>
                </div>
                {j.on.map((k, ki) => (
                  <div key={ki} className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="w-6 text-xs text-muted-foreground">{ki === 0 ? "on" : "and"}</span>
                    <Input value={k.left} onChange={(e) => setJoin({ on: j.on.map((x, y) => (y === ki ? { ...x, left: e.target.value } : x)) })} placeholder={`${step.primary}.column`} aria-label="Left key" className="h-8 w-64 font-mono text-xs" />
                    <span>=</span>
                    <Input value={k.right} onChange={(e) => setJoin({ on: j.on.map((x, y) => (y === ki ? { ...x, right: e.target.value } : x)) })} placeholder={`column of ${j.input}`} aria-label="Right key" className="h-8 w-56 font-mono text-xs" />
                    {j.on.length > 1 && <Button size="icon" variant="ghost" onClick={() => setJoin({ on: j.on.filter((_, y) => y !== ki) })} aria-label="Remove key pair"><X /></Button>}
                  </div>
                ))}
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="sm" variant="ghost" onClick={() => setJoin({ on: [...j.on, { left: "", right: "" }] })}><Plus /> Key pair</Button>
                  {!j.within ? (
                    <Button size="sm" variant="ghost" onClick={() => setJoin({ within: { column: "", from: "", to: "" } })}><Plus /> Date range</Button>
                  ) : (
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <span className="text-xs text-muted-foreground">where</span>
                      <Input value={j.within.column} onChange={(e) => setJoin({ within: { ...j.within!, column: e.target.value } })} placeholder={`${j.input}.event_date`} aria-label="Range column" className="h-8 w-48 font-mono text-xs" />
                      <span className="text-xs text-muted-foreground">between</span>
                      <Input value={j.within.from} onChange={(e) => setJoin({ within: { ...j.within!, from: e.target.value } })} placeholder="start" aria-label="Range start" className="h-8 w-44 font-mono text-xs" />
                      <span className="text-xs text-muted-foreground">and</span>
                      <Input value={j.within.to} onChange={(e) => setJoin({ within: { ...j.within!, to: e.target.value } })} placeholder="end" aria-label="Range end" className="h-8 w-44 font-mono text-xs" />
                      <Button size="icon" variant="ghost" onClick={() => setJoin({ within: null })} aria-label="Remove date range"><X /></Button>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
          <Button size="sm" variant="outline" onClick={() => set({ joins: [...(step.joins ?? []), { input: sources[0] ?? "", how: "left", on: [{ left: "", right: "" }] }] })}>
            <Plus /> Join another step or input
          </Button>
          <ColumnsEditor columns={step.columns ?? []} onChange={(c) => set({ columns: c })} label="Output columns"
            nameHint="None listed: every column of the primary, then the new columns of each join." />
        </div>
      )}

      {step.type === "pivot" && (
        <div className="space-y-3">
          <div className="grid gap-3 md:grid-cols-3">
            <Field label="Read from"><SourceSelect value={step.from ?? ""} sources={sources} onChange={(v) => set({ from: v })} label="Read from" /></Field>
            <Field label="Group by"><ListText value={step.group_by ?? []} onChange={(v) => set({ group_by: v })} label="Group by" placeholder="party_id" /></Field>
            <Field label="Pivot column"><Input value={step.pivot_column ?? ""} onChange={(e) => set({ pivot_column: e.target.value })} aria-label="Pivot column" className="font-mono text-xs" placeholder="product_line" /></Field>
          </div>
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <div className="text-sm font-medium">Values (value → column prefix)</div>
              <Button size="sm" variant="ghost" onClick={() => set({ values: { ...(step.values ?? {}), "": "" } })}><Plus /> Value</Button>
            </div>
            {Object.entries(step.values ?? {}).map(([value, prefix], i, all) => {
              const rebuild = (nv: string, np: string) => set({ values: Object.fromEntries(all.map(([v, p], j) => (j === i ? [nv, np] : [v, p]))) });
              return (
                <div key={i} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2">
                  <Input value={value} onChange={(e) => rebuild(e.target.value, prefix)} placeholder="LINE_A" aria-label="Pivot value" className="font-mono text-xs" />
                  <Input value={prefix} onChange={(e) => rebuild(value, e.target.value)} placeholder="line_a" aria-label="Column prefix" className="font-mono text-xs" />
                  <Button size="icon" variant="ghost" onClick={() => set({ values: Object.fromEntries(all.filter((_, j) => j !== i)) })} aria-label="Remove value"><X /></Button>
                </div>
              );
            })}
          </div>
          <MeasuresEditor measures={step.measures ?? []} onChange={(m) => set({ measures: m })} allowWhere={false} />
        </div>
      )}

      {step.type === "aggregate" && (
        <div className="space-y-3">
          <div className="grid gap-3 md:grid-cols-3">
            <Field label="Read from"><SourceSelect value={step.from ?? ""} sources={sources} onChange={(v) => set({ from: v })} label="Read from" /></Field>
            <Field label="Group by"><ListText value={step.group_by ?? []} onChange={(v) => set({ group_by: v })} label="Group by" placeholder="account_id" /></Field>
            <Field label="Filter (optional)"><Input value={step.filter ?? ""} onChange={(e) => set({ filter: e.target.value || null })} aria-label="Filter" className="font-mono text-xs" /></Field>
          </div>
          <MeasuresEditor measures={step.measures ?? []} onChange={(m) => set({ measures: m })} allowWhere />
        </div>
      )}

      {step.type === "union" && (
        <div className="space-y-2">
          <div className="text-sm font-medium">Stack these (same columns)</div>
          <div className="flex flex-wrap gap-2">
            {sources.map((s) => {
              const on = (step.inputs ?? []).includes(s);
              return (
                <Button key={s} size="sm" variant={on ? "default" : "outline"} onClick={() => set({ inputs: on ? (step.inputs ?? []).filter((x) => x !== s) : [...(step.inputs ?? []), s] })}>
                  <Mono className="text-xs">{s}</Mono>
                </Button>
              );
            })}
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={!!step.distinct} onChange={(e) => set({ distinct: e.target.checked })} /> Remove duplicate rows
          </label>
        </div>
      )}

      {step.type === "sql" && (
        <Field label="SELECT over the inputs and earlier steps" hint="Parameters are written :name. One statement, no DDL or DML.">
          <Textarea value={step.sql ?? ""} onChange={(e) => set({ sql: e.target.value })} aria-label="Step SQL" className="min-h-48 font-mono text-xs" />
        </Field>
      )}

      <details className="rounded-md border px-3 py-2 text-sm">
        <summary className="cursor-pointer text-muted-foreground">Run options</summary>
        <div className="mt-3 grid gap-3 md:grid-cols-3">
          <Field label="Run only when (optional)" hint="A SQL condition on the run settings, for example :is_month_end. When it is false, the step gives no rows.">
            <Input value={step.when ?? ""} onChange={(e) => set({ when: e.target.value || null })} aria-label="Run only when" className="font-mono text-xs" />
          </Field>
          <Field label="Compute" hint="Athena steps run first in AWS and write scratch tables (D103); locally every step runs on the chosen engine.">
            <NativeSelect value={step.compute ?? "spark"} onChange={(e) => {
              const compute = e.target.value as "spark" | "athena";
              // Athena steps take no keep or Spark hints (D156); clear them so the model stays valid
              set(compute === "athena" ? { compute, keep: "none", storage: null, hints: null, checkpoint: false } : { compute });
            }} aria-label="Compute">
              <option value="spark">Spark</option>
              <option value="athena">Athena</option>
            </NativeSelect>
          </Field>
        </div>
      </details>

      {(step.compute ?? "spark") === "spark" && <SpeedOptions step={step} sources={sources} onChange={onChange} />}
    </div>
  );
}

const KEEP_OPTIONS: { value: StepKeep; label: string; hint: string }[] = [
  { value: "none", label: "Do not keep", hint: "Spark works the step out again wherever a later step reads it." },
  { value: "cache", label: "Cache (memory)", hint: "Keep the rows in memory, so later steps that read it do not work it out again." },
  { value: "persist", label: "Persist (choose where)", hint: "Like cache, but you choose memory, disk or both. Use disk for very big steps." },
  { value: "checkpoint", label: "Checkpoint", hint: "Save the rows and forget how they were made. Good for long chains of steps." },
  { value: "table", label: "Work table", hint: "Write the rows to a work table. In LUMEN, a rerun can start after this step." },
];

/** Keep and hint options for one Spark step (D156): they change how Spark runs the step, never its rows. */
function SpeedOptions({ step, sources, onChange }: { step: ModelStep; sources: string[]; onChange: (s: ModelStep) => void }) {
  const keep = stepKeep(step);
  const hints = step.hints ?? {};
  const open = keep !== "none" || !!step.hints;
  return (
    <details className="rounded-md border px-3 py-2 text-sm" open={open}>
      <summary className="cursor-pointer text-muted-foreground">Speed options for big jobs</summary>
      <p className="mt-2 text-xs text-muted-foreground">
        A step that keeps its rows starts a new stage, so a big job runs as smaller Spark queries. These options never change the rows.
      </p>
      <div className="mt-3 grid gap-3 md:grid-cols-3">
        <Field label="Keep rows" hint={KEEP_OPTIONS.find((k) => k.value === keep)?.hint}>
          <NativeSelect value={keep} onChange={(e) => onChange(setKeep(step, e.target.value as StepKeep))} aria-label="Keep rows">
            {KEEP_OPTIONS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </NativeSelect>
        </Field>
        {keep === "persist" && (
          <Field label="Keep where">
            <NativeSelect value={step.storage ?? "memory_and_disk"} onChange={(e) => onChange({ ...step, storage: e.target.value as ModelStep["storage"] })} aria-label="Keep where">
              <option value="memory_and_disk">Memory, then disk</option>
              <option value="memory">Memory only</option>
              <option value="disk">Disk only</option>
            </NativeSelect>
          </Field>
        )}
        <Field label="Broadcast (small tables)" hint={`Small inputs or steps joined here. Spark copies them to every worker. Choose from: ${sources.join(", ")}`}>
          <ListText value={hints.broadcast ?? []} onChange={(v) => onChange(setHints(step, { broadcast: v }))} label="Broadcast" placeholder="pan" />
        </Field>
        <Field label="Repartition by (optional)" hint="Spread the rows by these columns, for example before a big join or group.">
          <ListText value={hints.repartition?.by ?? []} label="Repartition by" placeholder="merchant_account"
            onChange={(v) => onChange(setHints(step, { repartition: v.length || hints.repartition?.partitions ? { by: v, partitions: hints.repartition?.partitions ?? null } : null, coalesce: null }))} />
        </Field>
        <Field label="Parts (optional)" hint="How many parts to spread into. Empty lets Spark decide.">
          <Input type="number" min={1} value={hints.repartition?.partitions ?? ""} aria-label="Repartition parts"
            onChange={(e) => {
              const n = e.target.value ? Number(e.target.value) : null;
              const by = hints.repartition?.by ?? [];
              onChange(setHints(step, { repartition: by.length || n ? { by, partitions: n } : null, coalesce: null }));
            }} />
        </Field>
        <Field label="Coalesce (fewer parts) to, optional" hint="Fewer parts without moving rows around, for example before writing. Not with repartition.">
          <Input type="number" min={1} value={hints.coalesce ?? ""} aria-label="Coalesce parts"
            onChange={(e) => onChange(setHints(step, { coalesce: e.target.value ? Number(e.target.value) : null, repartition: null }))} />
        </Field>
      </div>
    </details>
  );
}

export function StepsBuilder({ spec, setSpec, preview, onVerify, verifying }: {
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  preview: ModelPreview | null;
  onVerify: () => void;
  verifying: boolean;
}) {
  const [selected, setSelected] = useState(0);
  const [adding, setAdding] = useState<StepType>("derive");
  if (spec.build.mode !== "steps") {
    return (
      <Callout tone="info" icon={<Workflow />} title="Build this model in steps" action={
        <Button size="sm" variant="outline" onClick={() => setSpec(toSteps(spec))} disabled={!spec.inputs.length}>
          <Workflow /> Start a multi-step build
        </Button>
      }>
        A chain of named steps, such as latest per key, join, aggregate or SQL. Each step is checked and shown on its own.
        Good for a master with many inputs.{hasBuild(spec) ? " The current build becomes the first step. A copy of it is kept, so you can go back." : " You choose the kind of the first step."}
      </Callout>
    );
  }
  const steps = spec.build.steps ?? [];
  const index = Math.min(selected, Math.max(steps.length - 1, 0));
  const step = steps[index];
  const stats = (name: string) => preview?.steps?.find((s) => s.name === name);
  const stale = preview && !preview.steps?.some((s) => s.name === step?.name);
  return (
    <div className="grid gap-5 lg:grid-cols-[18rem_minmax(0,1fr)]">
      <div className="min-w-0 space-y-3">
        <div className="space-y-1 rounded-lg border bg-muted/40 p-2">
          <div className="px-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Inputs</div>
          <div className="flex flex-wrap gap-1">
            {spec.inputs.map((i) => (
              <span key={i.alias} className="rounded border bg-background px-1.5 py-0.5 font-mono text-xs" title={i.ref}>{i.alias}</span>
            ))}
          </div>
        </div>
        <ol className="space-y-1" aria-label="Steps">
          {steps.map((s, i) => {
            const st = stats(s.name);
            const isOut = spec.build.output === s.name;
            return (
              <li key={i}>
                <button
                  type="button"
                  onClick={() => setSelected(i)}
                  className={cn("w-full rounded-lg border p-2 text-left transition-colors hover:bg-muted/60", i === index && "border-primary bg-primary/5")}
                  aria-current={i === index}
                >
                  <div className="flex items-center gap-2">
                    <span className="text-muted-foreground">{STEP_ICON[s.type]}</span>
                    <Mono className="truncate text-sm font-medium">{s.name}</Mono>
                    {isOut && <Star className="size-3.5 fill-current text-warning" aria-label="output step" />}
                    <span className="ml-auto text-xs text-muted-foreground">
                      {st?.error ? <AlertTriangle className="size-4 text-danger" aria-label="step error" /> : st?.rows != null ? `${st.rows} rows` : ""}
                    </span>
                  </div>
                  <div className="mt-0.5 flex items-center gap-1 text-xs text-muted-foreground">
                    {stepLabel(s.type)}
                    {stepReads(spec, s).length > 0 && <span className="truncate">· from {stepReads(spec, s).join(", ")}</span>}
                    {(st?.warnings.length ?? 0) > 0 && <Badge tone="warn" className="ml-auto">{st?.warnings.length}</Badge>}
                    {s.compute === "athena" && <Badge tone="info" className="ml-auto">Athena</Badge>}
                    {stepKeep(s) !== "none" && <Badge tone="info" className="ml-auto" title="Keeps its rows; a new stage starts here">{KEEP_OPTIONS.find((k) => k.value === stepKeep(s))?.label.split(" (")[0]}</Badge>}
                  </div>
                </button>
              </li>
            );
          })}
        </ol>
        <div className="flex gap-2">
          <NativeSelect value={adding} onChange={(e) => setAdding(e.target.value as StepType)} aria-label="Step type to add" className="h-9 flex-1 text-sm">
            {STEP_TYPES.map((t) => <option key={t.type} value={t.type} title={t.hint}>{t.label}</option>)}
          </NativeSelect>
          <Button size="sm" onClick={() => { setSpec(addStep(spec, newStep(spec, adding))); setSelected(steps.length); }}>
            <Plus /> Add step
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">{STEP_TYPES.find((t) => t.type === adding)?.hint}</p>
      </div>

      {!step && <p className="self-start rounded-lg border border-dashed p-4 text-sm text-muted-foreground">No step yet. Choose the kind of the first step, and add it.</p>}

      {step && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2 border-b pb-3">
            <span className="text-muted-foreground">{STEP_ICON[step.type]}</span>
            <div className="font-medium">{stepLabel(step.type)}</div>
            <div className="ml-auto flex flex-wrap items-center gap-1">
              <Button size="sm" variant={spec.build.output === step.name ? "secondary" : "outline"} disabled={spec.build.output === step.name}
                onClick={() => setSpec({ ...spec, build: { ...spec.build, output: step.name } })}>
                <Star /> {spec.build.output === step.name ? "Output step" : "Use as output"}
              </Button>
              <Button size="icon" variant="ghost" onClick={() => { setSpec(moveStep(spec, index, -1)); setSelected(Math.max(index - 1, 0)); }} disabled={index === 0} aria-label="Move step up"><ArrowUp /></Button>
              <Button size="icon" variant="ghost" onClick={() => { setSpec(moveStep(spec, index, 1)); setSelected(Math.min(index + 1, steps.length - 1)); }} disabled={index === steps.length - 1} aria-label="Move step down"><ArrowDown /></Button>
              <Button size="icon" variant="ghost" onClick={() => { setSpec(removeStep(spec, index)); setSelected(Math.max(index - 1, 0)); }} disabled={steps.length === 1} aria-label="Delete step"><Trash2 /></Button>
            </div>
          </div>
          <StepForm key={`${index}-${step.type}`} spec={spec} index={index} step={step} onChange={(s) => setSpec(updateStep(spec, index, s))} />
          <StepPreviewPanel name={step.name} preview={preview} stale={!!stale} onVerify={onVerify} verifying={verifying}
            onKeep={(keep) => setSpec(updateStep(spec, index, setKeep(step, keep)))} current={stepKeep(step)} />
        </div>
      )}
    </div>
  );
}

function StepPreviewPanel({ name, preview, stale, onVerify, verifying, onKeep, current }: {
  name: string; preview: ModelPreview | null; stale: boolean; onVerify: () => void; verifying: boolean;
  onKeep: (keep: StepKeep) => void; current: StepKeep;
}) {
  const st = preview?.steps?.find((s) => s.name === name);
  return (
    <div className="min-w-0 space-y-2 rounded-lg border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="text-sm font-medium">Step preview</div>
        {st?.rows != null && <Badge tone="info">{st.rows} rows</Badge>}
        {st && <span className="text-xs text-muted-foreground">{st.columns.length} columns</span>}
        <Button size="sm" variant="outline" className="ml-auto" onClick={onVerify} disabled={verifying}>
          <FlaskConical /> {verifying ? "Running…" : "Preview steps"}
        </Button>
      </div>
      {!preview && <p className="text-xs text-muted-foreground">Preview runs every step on the input data, or on made-up rows where there is none. It shows the row count and some rows for each step.</p>}
      {preview && !preview.ok && <p className="text-sm text-danger">{preview.error ?? "The model has errors; see Verify."}</p>}
      {stale && preview?.ok && <p className="text-xs text-muted-foreground">This step is not in the last preview. Preview again.</p>}
      {st?.error && <p className="text-sm text-danger">{st.error}</p>}
      {st?.unused && <p className="text-xs text-muted-foreground">Not used by the output step, so it does not run.</p>}
      {st?.warnings.filter((w) => w.kind !== "unused").map((w, i) => (
        <Callout key={i} tone="warn" icon={<AlertTriangle />} title={warningTitle(w.kind)}>{w.message}</Callout>
      ))}
      {current === "none" && st?.suggestions?.map((sg, i) => (
        <Callout key={`s${i}`} tone="info" icon={<Gauge />} title="Speed tip" action={
          <Button size="sm" variant="outline" onClick={() => onKeep(sg.keep)}>Keep with {sg.keep}</Button>
        }>{sg.message}</Callout>
      ))}
      {st && st.sample.length > 0 && <DataTable columns={st.columns} rows={st.sample} />}
    </div>
  );
}

export function ParamsEditor({ spec, setSpec, testValues, setTestValues }: {
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  testValues: Record<string, string>;
  setTestValues: (v: Record<string, string>) => void;
}) {
  const params = spec.params ?? [];
  const set = (next: ModelParam[]) => setSpec({ ...spec, params: next });
  const setOne = (i: number, patch: Partial<ModelParam>) => set(params.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <div>
          <div className="text-sm font-medium">Parameters</div>
          <p className="text-xs text-muted-foreground">Written <Mono className="text-xs">:name</Mono> in SQL and bound by the engine. Built in: <Mono className="text-xs">:business_date</Mono>, <Mono className="text-xs">:run_id</Mono>, <Mono className="text-xs">:is_month_end</Mono>.</p>
        </div>
        <Button size="sm" variant="ghost" onClick={() => set([...params, { name: "", type: "string", default: "" }])}><Plus /> Parameter</Button>
      </div>
      <div className="grid grid-cols-[minmax(8rem,1fr)_7rem_minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2 text-xs text-muted-foreground">
        <span>Name</span><span>Type</span><span>Default</span><span>Test value (preview)</span><span />
      </div>
      <div className="grid grid-cols-[minmax(8rem,1fr)_7rem_minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2">
        <Mono className="text-xs">business_date</Mono>
        <span className="text-xs">date</span>
        <span className="text-xs text-muted-foreground">today (UTC)</span>
        <Input type="date" value={testValues.business_date ?? ""} onChange={(e) => setTestValues({ ...testValues, business_date: e.target.value })} aria-label="Test business date" className="h-8 text-xs" />
        <span />
      </div>
      {params.map((p, i) => (
        <div key={i} className="grid grid-cols-[minmax(8rem,1fr)_7rem_minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2">
          <Input value={p.name} onChange={(e) => setOne(i, { name: e.target.value })} aria-label="Parameter name" className="h-8 font-mono text-xs" />
          <NativeSelect value={p.type} onChange={(e) => setOne(i, { type: e.target.value as ModelParam["type"] })} aria-label="Parameter type" className="h-8 text-xs">
            {["string", "integer", "decimal", "date", "boolean"].map((t) => <option key={t} value={t}>{t}</option>)}
          </NativeSelect>
          <Input value={p.default == null ? "" : String(p.default)} onChange={(e) => setOne(i, { default: e.target.value })} aria-label="Parameter default" className="h-8 font-mono text-xs" />
          <Input value={testValues[p.name] ?? ""} onChange={(e) => setTestValues({ ...testValues, [p.name]: e.target.value })} placeholder="default" aria-label="Parameter test value" className="h-8 font-mono text-xs" />
          <Button size="icon" variant="ghost" onClick={() => set(params.filter((_, j) => j !== i))} aria-label="Remove parameter"><X /></Button>
        </div>
      ))}
    </div>
  );
}

const LOAD_TEXT = {
  pattern: { merge: "Merge on the key", full: "Full rebuild", append: "Append" },
  when_no_rows: { skip: "Skip the write", succeed_empty: "Write and succeed", fail: "Fail the run" },
};

export function LoadForm({ spec, setSpec }: { spec: ModelSpec; setSpec: (s: ModelSpec) => void }) {
  const load = spec.load;
  const fixed = keepsHistory(spec);
  const set = (patch: Partial<ModelLoad>) => {
    const from = patch.pattern && patch.pattern !== "merge" ? withoutMerge(spec) : spec;
    setSpec({ ...from, load: { ...(from.load ?? DEFAULT_LOAD), ...patch } });
  };
  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-center gap-2">
        <div>
          <div className="text-sm font-medium">Load</div>
          <p className="text-xs text-muted-foreground">
            {load ? "How each run writes the table. LUMEN runs it as an Iceberg MERGE on an audit branch; locally the same outcome is computed in memory."
              : "Rebuilt in full on every run (keeping created_ts per key). Declare a load to merge on the key, detect changes and audit before publishing."}
            {fixed && " This table keeps history, so it merges on the key."}
          </p>
        </div>
        <Button size="sm" variant="outline" className="ml-auto" disabled={fixed} onClick={() => setSpec({ ...withoutMerge(spec), load: load ? null : DEFAULT_LOAD })}>
          {load ? "Use full rebuild" : "Declare the load"}
        </Button>
      </div>
      {load && (
        <div className="grid gap-3 md:grid-cols-4">
          <Field label="Pattern">
            <NativeSelect value={load.pattern} disabled={fixed} onChange={(e) => set({ pattern: e.target.value as ModelLoad["pattern"] })} aria-label="Load pattern">
              {Object.entries(LOAD_TEXT.pattern).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Change detection" hint="Record hash: unchanged rows keep updated_ts.">
            <NativeSelect value={load.change_detection} disabled={fixed} onChange={(e) => set({ change_detection: e.target.value as ModelLoad["change_detection"] })} aria-label="Change detection">
              <option value="record_hash">Record hash</option>
              <option value="none">None (every row updated)</option>
            </NativeSelect>
          </Field>
          <Field label="When the model produces no rows">
            <NativeSelect value={load.when_no_rows} onChange={(e) => set({ when_no_rows: e.target.value as ModelLoad["when_no_rows"] })} aria-label="When no rows">
              {Object.entries(LOAD_TEXT.when_no_rows).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Publish" hint="Write, audit, publish: tests run on a branch, and only a passing run reaches main.">
            <NativeSelect value={load.publish} onChange={(e) => set({ publish: e.target.value as ModelLoad["publish"] })} aria-label="Publish">
              <option value="wap">Write, audit, publish</option>
              <option value="direct">Direct</option>
            </NativeSelect>
          </Field>
          {load.pattern === "merge" && (
            <label className="col-span-full flex items-center gap-2 text-sm">
              <input type="checkbox" checked={load.delete_missing} onChange={(e) => set({ delete_missing: e.target.checked })} />
              Remove keys the model no longer produces
            </label>
          )}
          <RunAfterLoad spec={spec} setSpec={setSpec} />
        </div>
      )}
    </div>
  );
}
