import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, AlignLeft, ArrowLeft, ArrowRight, BookA, Bot, Check, CheckCircle2, ClipboardList, Code2, Database, FileText, FlaskConical, GitBranch, History, ListOrdered, Maximize2, Play, Plus, Rocket, Save, Search, Sparkles, SquareTerminal, Table2, Trash2, Undo2, Wand2, Workflow, X, XCircle } from "lucide-react";
import {
  api,
  type EngineOption,
  type HistoryAbout,
  type JoinOp,
  type LogLine,
  type ModelAgentResult,
  type ModelPreview,
  type ModelRule,
  type ModelSpec,
  type ModelTestResult,
  type OutputColumn,
  type PickableInput,
  type TargetColumn,
} from "@/api";
import { RunMessage } from "@/components/RunMessage";
import { requestsApi } from "@/requestsApi";
import { DataTable } from "@/components/DataTable";
import { ExampleDiff } from "@/components/ExampleDiff";
import { LiveRunLog, LogLines } from "@/components/RunLog";
import { ConnectorIcon } from "@/components/health";
import { TableFormatField } from "@/components/TableFormat";
import { ModelDomainRepoPanel } from "@/components/DomainRepoPublish";
import { LiveBanner, MakeLiveMart, ReadChoice } from "@/components/LiveMart";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SpeedFields } from "@/components/SpeedFields";
import { CodeColumns } from "@/components/CodeColumns";
import { KeysAndLinks } from "@/components/KeysAndLinks";
import { FillHistory } from "@/components/FillHistory";
import { ConfirmHistory, KeepHistory, MasterTypeField, ModelRows } from "@/components/KeepHistory";
import { fieldErrors, formatTime, plainError, speedLabel } from "@/format";
import { cn } from "@/lib/utils";
import { useEngines, useLlmStatus, useModel, useModelData, useModelInputs, useModelSkills } from "@/queries";
import { AssetLock } from "@/components/AssetLock";
import { href } from "@/router";
import { MODEL_STATUS } from "./ModelsPage";
import { EngineBadge } from "./ObjectPage";
import { BUILD_NAME, JOIN_OPS, TOTAL_CHOICES, addInput, asJoinValue, aliasProblem, bringBack, compileMapping, emptySpec, groupColumns, hasBuild, joinByLine, keepsHistory, lineJoinNote, type CheckChange, leftColumns, nextPair, pairWithLeft, pairWithOp, pairWithValue, outOfDate, ownSettings, parseKey, removeChecks, removeInput, renameInput, sameBuild, setLayer, setPrimary, setTotal, toSql, totalChoice, type TotalChoice, undoChecks, undoTitle, warningTitle, withoutLinkInputs, withoutOpenLinks, withSuggestion } from "./modelEdit";
import { BuiltBadge, ChangedRows } from "./ChangedRows";
import { ColumnTicks } from "./ColumnTicks";
import { FormulaBox } from "./FormulaBox";
import { ModelDayCheck } from "./ModelDayCheck";
import { OutOfDateChecks, useCheckRewrites } from "./OutOfDateChecks";
import { LoadForm, ParamsEditor, StepsBuilder } from "./ModelSteps";
import { ModelFlow, SqlVisual } from "./SqlVisual";

const TAB_OF: Record<ModelSpec["build"]["mode"], string> = { mapping: "visual", sql: "sql", steps: "steps" };

const SOURCE_LABEL: Record<string, { label: string; tone: "good" | "warn" | "info" | "muted" }> = {
  datalake: { label: "datalake data", tone: "good" },
  synthetic: { label: "synthetic sample", tone: "warn" },
  computed: { label: "model preview", tone: "info" },
  preview: { label: "model preview", tone: "info" },
  base: { label: "base table", tone: "good" },
  "base table": { label: "base table", tone: "good" },
  "master table": { label: "master table", tone: "good" },
  "base table, every version": { label: "base table, every version", tone: "good" },
  "master table, every version": { label: "master table, every version", tone: "good" },
};

function SourceBadge({ source }: { source: string }) {
  const s = SOURCE_LABEL[source] ?? { label: source, tone: "muted" as const };
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

function Step({ n, title, description, children, actions }: { n: number; title: string; description?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <Card className="p-0">
      <CardHeader className="flex flex-row items-start justify-between gap-3 border-b px-5 py-4">
        <div className="flex items-start gap-3">
          <span className="grid size-6 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">{n}</span>
          <div>
            <CardTitle className="text-base">{title}</CardTitle>
            {description && <CardDescription className="mt-0.5">{description}</CardDescription>}
          </div>
        </div>
        {actions}
      </CardHeader>
      <div className="space-y-4 p-5">{children}</div>
    </Card>
  );
}

// Inputs: catalog checkout -------------------------------------------------------------------------

function InputPicker({ picks, spec, onAdd }: { picks: PickableInput[]; spec: ModelSpec; onAdd: (p: PickableInput) => void }) {
  const [q, setQ] = useState("");
  const taken = new Set(spec.inputs.map((i) => i.ref));
  const hits = picks
    .filter((p) => p.ref !== spec.model && !taken.has(p.ref))
    .filter((p) => !q || `${p.ref} ${p.system} ${p.group ?? ""} ${p.description ?? ""}`.toLowerCase().includes(q.toLowerCase()))
    .slice(0, 8);
  return (
    <div className="rounded-lg border bg-muted/30 p-3">
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search objects and models to add…" className="pl-8" aria-label="Search inputs" />
      </div>
      <ul className="mt-2 divide-y">
        {hits.map((p) => (
          <li key={`${p.kind}-${p.ref}`} className="flex items-center gap-3 py-2">
            <ConnectorIcon connector={p.connector} className="size-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0 flex-1">
              <Mono className="font-medium">{p.ref}</Mono>
              <div className="truncate text-xs text-muted-foreground">
                {p.system} · {p.columns.length} columns · key {p.key.join(", ")}
              </div>
            </div>
            <SourceBadge source={p.data} />
            <Button size="sm" variant="outline" onClick={() => onAdd(p)} aria-label={`Add ${p.ref}`}>
              <Plus /> Add
            </Button>
          </li>
        ))}
        {hits.length === 0 && <li className="py-3 text-center text-sm text-muted-foreground">No matching objects</li>}
      </ul>
    </div>
  );
}

/** The short name of an input. It is saved when the person leaves the box, so half a name never reaches the model, and
 *  a name PRISM refuses stays in the box with the reason (D221). */
function AliasInput({ value, label, problem, onCommit }: { value: string; label: string; problem: (alias: string) => string | null; onCommit: (alias: string) => void }) {
  const [text, setText] = useState(value);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setText(value);
    setError(null);
  }, [value]);
  const save = () => {
    const alias = text.trim();
    const why = alias === value ? null : problem(alias);
    setError(why);
    if (!why && alias !== value) onCommit(alias);
  };
  return (
    <>
      <Input value={text} onChange={(e) => setText(e.target.value)} onBlur={save} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
        className="h-7 w-24 font-mono text-xs" aria-label={label} aria-invalid={!!error} />
      {error && <span className="text-danger" role="alert">{error}</span>}
    </>
  );
}

function InputTray({
  spec,
  pickOf,
  preview,
  onRemove,
  onAlias,
  setSpec,
}: {
  spec: ModelSpec;
  pickOf: (ref: string) => PickableInput | undefined;
  preview: ModelPreview | null;
  onRemove: (alias: string) => void;
  onAlias: (index: number, alias: string) => void;
  setSpec: (s: ModelSpec) => void;
}) {
  if (spec.inputs.length === 0) {
    return <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">Add the objects this model reads.</div>;
  }
  return (
    <ul className="space-y-2">
      {spec.inputs.map((inp, i) => {
        const pick = pickOf(inp.ref);
        const seen = preview?.inputs?.find((x) => x.alias === inp.alias);
        return (
          <li key={inp.ref} className="rounded-lg border bg-card p-3">
            <div className="flex items-center gap-2">
              <ConnectorIcon connector={pick?.connector ?? "model"} className="size-4 text-muted-foreground" />
              <Mono className="min-w-0 flex-1 truncate font-medium">{inp.ref}</Mono>
              {i === 0 && spec.build.mode === "mapping" && <Badge tone="info">primary</Badge>}
              <SourceBadge source={seen?.source ?? pick?.data ?? "synthetic"} />
              <Button size="icon" variant="ghost" onClick={() => onRemove(inp.alias)} aria-label={`Remove ${inp.ref}`}>
                <X />
              </Button>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <label className="flex items-center gap-1.5">
                short name
                <AliasInput value={inp.alias} label={`Alias of ${inp.ref}`} problem={(alias) => aliasProblem(spec, i, alias)} onCommit={(alias) => onAlias(i, alias)} />
              </label>
              <ReadChoice spec={spec} index={i} setSpec={setSpec} hasVersions={pick?.keeps_history} />
              <span>{pick?.columns.length ?? "?"} columns</span>
              <span>key {pick?.key.join(", ")}</span>
              {seen && <span>{seen.rows} rows in preview</span>}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

// Build: visual mapping ----------------------------------------------------------------------------

/** The fixed value of a join pair (D225). It is saved when the person leaves the box. A typed text gets its quotes. */
function JoinValueInput({ value, onCommit }: { value: string; onCommit: (value: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => {
    const made = asJoinValue(text);
    setText(made);
    if (made !== value) onCommit(made);
  };
  return (
    <Input value={text} onChange={(e) => setText(e.target.value)} onBlur={save} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
      placeholder="sale, 100 or :business_date" title="A text, a number, a date such as DATE '2026-01-31', or a parameter such as :business_date. PRISM puts a text in quotes."
      className="h-8 w-48 font-mono text-xs" aria-label="Fixed value" />
  );
}

function VisualBuilder({ spec, setSpec, columnsOf, keyOf, onSuggest, suggesting }: {
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  columnsOf: (ref: string) => string[];
  keyOf: (ref: string) => string[];
  onSuggest: () => void;
  suggesting: boolean;
}) {
  const m = spec.build.mapping;
  // The target column whose large box is open. The box closes when that column is not at its place any more, so a
  // formula never lands in another column.
  const [formula, setFormula] = useState<{ at: number; name: string } | null>(null);
  const inBox = formula && m?.columns[formula.at]?.name === formula.name ? m.columns[formula.at] : null;
  useEffect(() => {
    if (formula && !inBox) setFormula(null);
  }, [formula, inBox]);
  if (!m) return null;
  const setMapping = (patch: Partial<typeof m>) => setSpec({ ...spec, build: { ...spec.build, mapping: { ...m, ...patch } } });
  const joinable = spec.inputs.filter((i) => i.alias !== m.primary && !m.joins.some((j) => j.input === i.alias));
  const setColumn = (i: number, patch: Partial<TargetColumn>) =>
    setMapping({ columns: m.columns.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  const groups = groupColumns(m);
  const keyIsGroups = !groups || (groups.length === spec.key.length && groups.every((g) => spec.key.includes(g)));
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <Label>{groups ? "Primary input" : "Primary input (one output row per row of this input)"}</Label>
          <NativeSelect value={m.primary} onChange={(e) => setSpec(setPrimary(spec, e.target.value, columnsOf, keyOf))} aria-label="Primary input" className="mt-1 w-56">
            {spec.inputs.map((i) => (
              <option key={i.alias} value={i.alias}>{i.alias} ({i.ref})</option>
            ))}
          </NativeSelect>
        </div>
        <Button variant="outline" size="sm" onClick={onSuggest} disabled={suggesting || !spec.inputs.length}>
          <Wand2 /> {suggesting ? "Suggesting…" : "Suggest joins and columns"}
        </Button>
      </div>

      <div className="space-y-2">
        <div className="text-sm font-medium">Joins</div>
        {m.joins.map((j, ji) => {
          const ref = spec.inputs.find((i) => i.alias === j.input)?.ref ?? "";
          const lefts = leftColumns(spec, j.input, columnsOf);
          const setJoin = (patch: Partial<typeof j>) => setMapping({ joins: m.joins.map((x, k) => (k === ji ? { ...x, ...patch } : x)) });
          return (
            <div key={j.input} className="rounded-lg border p-3">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <NativeSelect value={j.how} onChange={(e) => setJoin({ how: e.target.value as "left" | "inner" })} className="h-8 w-96 max-w-full" aria-label={`Join type for ${j.input}`}>
                  <option value="left">Keep all rows, even with no match (left join)</option>
                  <option value="inner">Keep only matching rows (inner join)</option>
                </NativeSelect>
                <Mono className="font-medium">{j.input}</Mono>
                <span className="text-xs text-muted-foreground">({ref})</span>
                <Button size="icon" variant="ghost" className="ml-auto" onClick={() => setMapping({ joins: m.joins.filter((_, k) => k !== ji) })} aria-label={`Remove join ${j.input}`}>
                  <Trash2 />
                </Button>
              </div>
              {j.on.map((k, ki) => {
                const setPair = (pair: typeof k) => setJoin({ on: j.on.map((x, y) => (y === ki ? pair : x)) });
                const fixed = k.value != null;
                return (
                  <div key={ki} className="mt-2 flex flex-wrap items-center gap-2 text-sm">
                    <span className="w-6 text-xs text-muted-foreground">{ki === 0 ? "on" : "and"}</span>
                    <NativeSelect value={fixed ? "" : k.left ?? ""} onChange={(e) => setPair(e.target.value ? pairWithLeft(k, e.target.value) : pairWithValue(k, ""))} className="h-8 w-60 font-mono text-xs" aria-label="Column in the primary input">
                      {!fixed && k.left && !lefts.includes(k.left) && <option value={k.left}>{k.left}</option>}
                      {lefts.map((c) => <option key={c} value={c}>{c}</option>)}
                      <option value="">A fixed value…</option>
                    </NativeSelect>
                    {fixed && <JoinValueInput value={k.value ?? ""} onCommit={(value) => setPair(pairWithValue(k, value))} />}
                    <NativeSelect value={k.op ?? "="} onChange={(e) => setPair(pairWithOp(k, e.target.value as JoinOp))} className="h-8 w-20 font-mono" aria-label="How the two are compared"
                      title="= the same. ≠ not the same. < smaller or earlier. ≤ smaller or the same. > larger or later. ≥ larger or the same.">
                      {JOIN_OPS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                    </NativeSelect>
                    <NativeSelect value={k.right} onChange={(e) => setPair({ ...k, right: e.target.value })} className="h-8 w-56 font-mono text-xs" aria-label="Column in the joined input">
                      {!columnsOf(ref).includes(k.right) && <option value={k.right}>{k.right}</option>}
                      {columnsOf(ref).map((c) => <option key={c} value={c}>{j.input}.{c}</option>)}
                    </NativeSelect>
                    {j.on.length > 1 && (
                      <Button size="icon" variant="ghost" onClick={() => setJoin({ on: j.on.filter((_, y) => y !== ki) })} aria-label="Remove key pair"><X /></Button>
                    )}
                  </div>
                );
              })}
              <Button size="sm" variant="ghost" className="mt-1" onClick={() => setJoin({ on: [...j.on, nextPair(spec, j.input, j.on, columnsOf, keyOf)] })}>
                <Plus /> Key pair
              </Button>
            </div>
          );
        })}
        {joinable.length > 0 && (
          <NativeSelect
            value=""
            onChange={(e) => {
              const alias = e.target.value;
              setMapping({ joins: [...m.joins, { input: alias, how: "left", on: [nextPair(spec, alias, [], columnsOf, keyOf)] }] });
            }}
            className="h-8 w-64"
            aria-label="Add a join"
          >
            <option value="">+ Join another input…</option>
            {joinable.map((i) => <option key={i.alias} value={i.alias}>{i.alias} ({i.ref})</option>)}
          </NativeSelect>
        )}
      </div>

      <div>
        <Label>Filters (one SQL condition per line)</Label>
        <Textarea
          value={m.filters.join("\n")}
          onChange={(e) => setMapping({ filters: e.target.value.split("\n").filter((l) => l.trim()) })}
          placeholder={`${leftColumns(spec, m.joins[0]?.input ?? "", columnsOf)[0] ?? "input.column"} <> 'value'`}
          className="mt-1 font-mono text-xs"
          aria-label="Filters"
        />
      </div>

      <ColumnTicks spec={spec} setSpec={setSpec} columnsOf={columnsOf} />

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <div className="text-sm font-medium">Target columns ({m.columns.length})</div>
          <Button size="sm" variant="ghost" onClick={() => setMapping({ columns: [...m.columns, { name: "", expr: "" }] })}>
            <Plus /> Column
          </Button>
        </div>
        {groups && (
          <Callout tone="info" icon={<Table2 />} title={groups.length ? `One row for each different ${groups.join(", ")}` : "One row in all"} action={
            !keyIsGroups && groups.length > 0 && (
              <Button size="sm" variant="outline" onClick={() => setSpec({ ...spec, key: groups })}>Make {groups.join(", ")} the key</Button>
            )
          }>
            {groups.length ? "The columns with a total add up the rows of each group. The columns with no total say what a group is." : "Every column is a total of all the rows. A table needs a key: add a column with a fixed value, such as 'all', and tick Key on it."}
          </Callout>
        )}
        <div className="max-h-96 overflow-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-muted text-xs text-muted-foreground">
              <tr>
                <th className="w-12 px-2 py-1.5 text-left font-medium">Key</th>
                <th className="w-64 px-2 py-1.5 text-left font-medium">Name</th>
                <th className="w-60 px-2 py-1.5 text-left font-medium" title="Choose a total to get one row for each group, not one row for each input row.">Total</th>
                <th className="px-2 py-1.5 text-left font-medium">Expression</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {m.columns.map((c, i) => (
                <tr key={i} className="border-t">
                  <td className="px-2 py-1">
                    <input
                      type="checkbox"
                      checked={spec.key.includes(c.name)}
                      disabled={!!c.total}
                      title={c.total ? "A total cannot be a key column." : undefined}
                      onChange={(e) => setSpec({ ...spec, key: e.target.checked ? [...spec.key, c.name] : spec.key.filter((k) => k !== c.name) })}
                      aria-label={`${c.name} is a key column`}
                    />
                  </td>
                  <td className="px-2 py-1">
                    <Input value={c.name} onChange={(e) => setColumn(i, { name: e.target.value })} className="h-7 font-mono text-xs" aria-label="Column name" />
                  </td>
                  <td className="px-2 py-1">
                    <NativeSelect value={totalChoice(c)} onChange={(e) => setSpec(setTotal(spec, i, e.target.value as TotalChoice))} className="h-7 w-56 text-xs" aria-label={`Total of ${c.name}`}>
                      <option value="">{groups ? "Group by this column" : "No total"}</option>
                      {TOTAL_CHOICES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                    </NativeSelect>
                  </td>
                  <td className="px-2 py-1">
                    <div className="flex items-center gap-1">
                      <Input value={c.expr} onChange={(e) => setColumn(i, { expr: e.target.value })} disabled={totalChoice(c) === "rows"} className="h-7 font-mono text-xs" aria-label="Column expression" />
                      <Button size="icon" variant="ghost" className="size-7 shrink-0" onClick={() => setFormula({ at: i, name: c.name })} disabled={totalChoice(c) === "rows"}
                        aria-label={`Open the formula of ${c.name}`} title="Write the formula in a large box, with the columns and ready patterns.">
                        <Maximize2 />
                      </Button>
                    </div>
                  </td>
                  <td className="px-1">
                    <Button size="icon" variant="ghost" onClick={() => setMapping({ columns: m.columns.filter((_, j) => j !== i) })} aria-label={`Remove column ${c.name}`}>
                      <Trash2 />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      {formula && inBox && (
        <FormulaBox
          name={inBox.name}
          expr={inBox.expr}
          total={TOTAL_CHOICES.find((t) => t.value === inBox.total)?.label}
          inputs={spec.inputs.map((i) => ({ alias: i.alias, ref: i.ref, columns: columnsOf(i.ref), joined: i.alias === m.primary || m.joins.some((j) => j.input === i.alias) }))}
          onUse={(expr) => setColumn(formula.at, { expr })}
          onClose={() => setFormula(null)}
        />
      )}
    </div>
  );
}

// Build: SQL ---------------------------------------------------------------------------------------

function SqlEditor({ spec, setSpec, onConvert, columnsOf, compiled }: { spec: ModelSpec; setSpec: (s: ModelSpec) => void; onConvert: (s: ModelSpec) => void; columnsOf: (ref: string) => string[]; compiled?: string }) {
  // A mapping with columns shows the SQL it makes. A new model has none, so its SQL can be typed at once.
  const fromMapping = spec.build.mode === "mapping" && hasBuild(spec);
  const sql = fromMapping && spec.build.mapping ? compileMapping(spec.build.mapping) : (spec.build.sql ?? "");
  if (spec.build.mode === "steps") {
    return (
      <div className="space-y-2">
        <Callout tone="info" icon={<Code2 />} title="Built in steps">
          The steps compile to one query, each step a common table expression. Edit the steps in the Steps tab; a single step can be written as SQL there.
        </Callout>
        {compiled ? <SqlBlock sql={compiled} /> : <p className="text-xs text-muted-foreground">Verify the model to see its compiled SQL.</p>}
      </div>
    );
  }
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_15rem]">
      <div className="space-y-2">
        {fromMapping && (
          <Callout tone="info" icon={<Code2 />} title="This SQL is made from the visual mapping" action={
            <Button size="sm" variant="outline" onClick={() => onConvert(toSql(spec))}>Edit this SQL</Button>
          }>
            Press Edit this SQL to change it here. The Visual tab then reads your SQL.
          </Callout>
        )}
        <Textarea
          value={sql}
          onChange={(e) => setSpec({ ...spec, build: { mode: "sql", sql: e.target.value, mapping: null } })}
          readOnly={fromMapping}
          spellCheck={false}
          className={cn("min-h-80 font-mono text-xs leading-5", fromMapping && "bg-muted/50")}
          placeholder={"SELECT ...\nFROM <alias>\nLEFT JOIN <alias> ON ..."}
          aria-label="Model SQL"
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs text-muted-foreground">One SELECT. Each input's alias is its table name. Keep to portable SQL so Spark can run it later.</p>
          {!fromMapping && sql.trim() && (
            <Button
              size="sm"
              variant="outline"
              onClick={async () => {
                const { sql } = await api.formatSql(spec.build.sql ?? "");
                setSpec({ ...spec, build: { mode: "sql", sql, mapping: null } });
              }}
            >
              <AlignLeft /> Format SQL
            </Button>
          )}
        </div>
      </div>
      <div className="max-h-96 overflow-auto rounded-lg border p-3 text-xs">
        <div className="mb-2 font-medium">Tables</div>
        {spec.inputs.map((i) => (
          <details key={i.alias} open className="mb-2">
            <summary className="cursor-pointer font-mono font-medium">{i.alias} <span className="font-sans text-muted-foreground">({i.ref})</span></summary>
            <ul className="mt-1 space-y-0.5 pl-3 font-mono text-muted-foreground">
              {columnsOf(i.ref).map((c) => <li key={c}>{c}</li>)}
            </ul>
          </details>
        ))}
      </div>
    </div>
  );
}

// Build: agent ------------------------------------------------------------------------------------

function AgentPanel({ domain, spec, onApply }: { domain: string; spec: ModelSpec; onApply: (r: ModelAgentResult) => void }) {
  const skills = useModelSkills();
  const llm = useLlmStatus();
  const [skill, setSkill] = useState("conform_and_join");
  const [prompt, setPrompt] = useState(spec.agent?.prompt ?? "");
  const [result, setResult] = useState<ModelAgentResult | null>(null);
  const draft = useMutation({
    mutationFn: () => api.agentDraft(domain, { model: spec.model || "new_model", layer: spec.layer, inputs: spec.inputs, skill, prompt }),
    onSuccess: setResult,
  });
  const fits = (skills.data ?? []).filter((s) => s.layers.includes(spec.layer));
  useEffect(() => {
    if (fits.length && !fits.some((s) => s.name === skill)) setSkill(fits[0].name);
  }, [spec.layer, fits, skill]);
  return (
    <div className="space-y-4">
      <div>
        <Label>Skill</Label>
        <div className="mt-1.5 grid gap-2 sm:grid-cols-2">
          {fits.map((s) => (
            <button
              key={s.name}
              type="button"
              onClick={() => setSkill(s.name)}
              className={cn("rounded-lg border p-3 text-left transition-colors hover:bg-accent/60", skill === s.name && "border-primary bg-info-soft")}
              aria-pressed={skill === s.name}
            >
              <div className="text-sm font-medium">{s.title}</div>
              <div className="mt-0.5 text-xs text-muted-foreground">{s.description}</div>
            </button>
          ))}
        </div>
      </div>
      <div>
        <Label>What should the model do?</Label>
        <Textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          className="mt-1 min-h-24"
          placeholder="One row per settlement entry, with the currency name, a signed gross and net amount, and total fees."
          aria-label="Prompt for the agent"
        />
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={() => draft.mutate()} disabled={draft.isPending || !spec.inputs.length}>
          <Sparkles /> {draft.isPending ? "Drafting…" : "Generate requirements and SQL"}
        </Button>
        <span className="text-xs text-muted-foreground">
          {llm.data?.state === "connected" ? "Uses your LLM connection." : "No tested LLM connection: you get the rule-based suggestion."}{" "}
          <a href={href.settings("llm")}>Settings</a>
        </span>
      </div>
      <ErrorState error={draft.error} />
      {result && (
        <div className="space-y-3 rounded-lg border p-4">
          {result.notice && <Callout tone="warn" icon={<AlertTriangle />} title="Rule-based suggestion">{result.notice}</Callout>}
          <div className="flex items-center gap-2 text-sm font-medium">
            <Bot className="size-4 text-primary" />
            {result.drafter === "ai" ? `Drafted by ${result.model}${result.tries > 1 ? ` after ${result.tries} tries` : ""}` : "Suggested from the inputs"}
          </div>
          {(result.spec.agent?.requirements ?? []).length > 0 && (
            <div>
              <div className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Requirements</div>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">
                {result.spec.agent?.requirements.map((r) => <li key={r}>{r}</li>)}
              </ul>
            </div>
          )}
          {(result.spec.agent?.rationale ?? []).length > 0 && (
            <div className="text-sm text-muted-foreground">{result.spec.agent?.rationale.join(" ")}</div>
          )}
          <pre className="max-h-64 overflow-auto rounded-md bg-muted p-3 font-mono text-xs">{result.preview.sql ?? result.spec.build.sql}</pre>
          <div className="flex items-center gap-3 text-xs text-muted-foreground">
            {result.preview.ok ? (
              <span className="flex items-center gap-1 text-success"><CheckCircle2 className="size-3.5" /> Runs on the test data: {result.preview.row_count} rows</span>
            ) : (
              <span className="text-danger">{result.preview.error}</span>
            )}
            <span>Key: {result.spec.key.join(", ")}</span>
            <span>{result.spec.tests.business.length} rules</span>
          </div>
          <Button onClick={() => onApply(result)}><CheckCircle2 /> Apply to the model</Button>
        </div>
      )}
    </div>
  );
}

// Preview and tests -------------------------------------------------------------------------------

const TEST_TONE: Record<string, "good" | "bad" | "warn" | "muted"> = { passed: "good", failed: "bad", warned: "warn", error: "bad" };

function TestsList({ tests, onRemove, busy }: { tests: ModelTestResult[]; onRemove: (tests: ModelTestResult[]) => void; busy: boolean }) {
  return (
    <ul className="divide-y rounded-lg border">
      {tests.map((t) => {
        const broken = t.status === "failed" || t.status === "error";
        return (
          <li key={`${t.kind} ${t.name}`} className={cn("px-3 py-2 text-sm", broken ? "bg-danger-soft/40" : t.status === "warned" && "bg-warning-soft/40")}>
            <div className="flex items-center gap-2">
              <Badge tone={TEST_TONE[t.status] ?? "muted"}>{t.status}</Badge>
              <Mono>{t.name}</Mono>
              {t.rule && <Mono className="truncate text-xs text-muted-foreground">{t.rule}</Mono>}
              {t.kind !== "generated" && t.status !== "passed" && (
                <Button size="icon" variant="ghost" className="ml-auto shrink-0" disabled={busy} onClick={() => onRemove([t])} aria-label={`Remove check ${t.name}`} title="Remove this check"><Trash2 /></Button>
              )}
            </div>
            <div className="mt-0.5 text-xs text-muted-foreground">{t.message}</div>
            {t.compare && t.compare.length > 0 ? <div className="mt-1.5"><ExampleDiff name={t.name} compare={t.compare} tested={t.tested_columns} total={t.compare_rows} about={t.description} /></div> : t.samples.length > 0 && t.status !== "passed" && (
              <pre className="mt-1 max-h-32 overflow-auto rounded bg-card p-2 font-mono text-[11px]">{t.samples.map((s) => JSON.stringify(s)).join("\n")}</pre>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function RulesEditor({ spec, setSpec }: { spec: ModelSpec; setSpec: (s: ModelSpec) => void }) {
  const rules = spec.tests.business;
  const set = (next: ModelRule[]) => setSpec({ ...spec, tests: { ...spec.tests, business: next } });
  return (
    <div className="space-y-2">
      {rules.map((r, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2">
          <Input value={r.name} onChange={(e) => set(rules.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} className="h-8 w-44 font-mono text-xs" aria-label="Rule name" />
          <Input value={r.rule} onChange={(e) => set(rules.map((x, j) => (j === i ? { ...x, rule: e.target.value } : x)))} className="h-8 min-w-60 flex-1 font-mono text-xs" aria-label="Rule condition" />
          <NativeSelect value={r.status} onChange={(e) => set(rules.map((x, j) => (j === i ? { ...x, status: e.target.value as ModelRule["status"] } : x)))} className="h-8 w-32" aria-label="Rule status">
            <option value="to_confirm">Warn only</option>
            <option value="active">Stop the run</option>
          </NativeSelect>
          <Button size="icon" variant="ghost" onClick={() => set(rules.filter((_, j) => j !== i))} aria-label={`Remove rule ${r.name}`}><Trash2 /></Button>
        </div>
      ))}
      <Button size="sm" variant="ghost" onClick={() => set([...rules, { name: `rule_${rules.length + 1}`, rule: "", status: "to_confirm" }])}>
        <Plus /> Business rule
      </Button>
    </div>
  );
}

// The wizard --------------------------------------------------------------------------------------

export const WIZARD_STEPS = [
  { id: "target", title: "Target", hint: "Name and layer" },
  { id: "inputs", title: "Inputs", hint: "Pick catalog objects" },
  { id: "build", title: "Build", hint: "Agent drafts, you review" },
  { id: "verify", title: "Verify", hint: "Key, tests and data" },
  { id: "publish", title: "Review and publish", hint: "Columns, publish, run" },
] as const;

function Stepper({ current, reachable, onGo }: { current: number; reachable: (i: number) => boolean; onGo: (i: number) => void }) {
  return (
    <ol data-tour="model" className="grid grid-cols-2 gap-2 sm:grid-cols-5" aria-label="Wizard steps">
      {WIZARD_STEPS.map((s, i) => {
        const done = i < current;
        const active = i === current;
        return (
          <li key={s.id}>
            <button
              type="button"
              onClick={() => onGo(i)}
              disabled={!reachable(i)}
              aria-current={active ? "step" : undefined}
              className={cn(
                "flex w-full items-center gap-2.5 rounded-lg border px-3 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50",
                active ? "border-primary bg-info-soft" : "bg-card hover:bg-accent/60",
              )}
            >
              <span
                className={cn(
                  "grid size-6 shrink-0 place-items-center rounded-full text-xs font-semibold",
                  active ? "bg-primary text-primary-foreground" : done ? "bg-success text-white" : "bg-muted text-muted-foreground",
                )}
              >
                {done ? <Check className="size-3.5" /> : i + 1}
              </span>
              <span className="min-w-0">
                <span className="block truncate text-sm font-medium">{s.title}</span>
                <span className="block truncate text-xs text-muted-foreground">{s.hint}</span>
              </span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

/** A plain modal: no dialog dependency. Escape or the backdrop closes it. */
export function Modal({ title, onClose, children }: { title: ReactNode; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={typeof title === "string" ? title : "Details"}>
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative flex max-h-[90vh] w-full max-w-6xl flex-col rounded-xl border bg-background shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
          <div className="text-base font-semibold">{title}</div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close"><X /></Button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-5">{children}</div>
      </div>
    </div>
  );
}

function Summary({ label, value, tone }: { label: string; value: ReactNode; tone?: "good" | "bad" | "warn" }) {
  return (
    <div className="rounded-lg border bg-card px-3 py-2">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={cn("text-lg font-semibold tabular-nums", tone === "good" && "text-success", tone === "bad" && "text-danger", tone === "warn" && "text-warning")}>
        {value}
      </div>
    </div>
  );
}

function TargetColumnsTable({ columns, keyCols }: { columns: OutputColumn[]; keyCols: string[] }) {
  if (!columns.length) return <p className="text-sm text-muted-foreground">Run the verification step to see the target columns.</p>;
  return (
    <div className="max-h-80 overflow-auto rounded-lg border">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-muted text-xs text-muted-foreground">
          <tr>
            <th className="px-3 py-1.5 text-left font-medium">Column</th>
            <th className="px-3 py-1.5 text-left font-medium">Type</th>
            <th className="px-3 py-1.5 text-left font-medium">Description</th>
          </tr>
        </thead>
        <tbody>
          {columns.map((c) => (
            <tr key={c.name} className="border-t">
              <td className="px-3 py-1.5">
                <Mono>{c.name}</Mono> {keyCols.includes(c.name) && <Badge tone="info" className="ml-1">key</Badge>}
              </td>
              <td className="px-3 py-1.5"><Mono className="text-xs text-muted-foreground">{c.type}</Mono></td>
              <td className="px-3 py-1.5 text-xs text-muted-foreground">{c.description ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SqlBlock({ sql }: { sql: string }) {
  return <pre className="max-h-96 overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-5">{sql}</pre>;
}

/** A new model starts on the agent tab (D132): the agent drafts, the person reviews in Visual, SQL or Steps. */
function newSpec(domain: string, layer?: string | null, prompt?: string | null): ModelSpec {
  const spec = emptySpec(domain);
  const layers: ModelSpec["layer"][] = ["base", "master", "mart"];
  const chosen = layers.find((l) => l === layer) ?? spec.layer;
  return { ...setLayer(spec, chosen, true), agent: prompt ? { prompt, requirements: [], rationale: [] } : spec.agent };
}

/** What a preview depends on: all of the model but the end of day check, which reads tables and not the preview (D209), and the
 *  links that are not complete. */
const forPreview = (spec: ModelSpec) => ({ ...withoutOpenLinks(spec), day_check: null });
const previewed = (spec: ModelSpec) => JSON.stringify(forPreview(spec));

export function ModelDesigner({ domain, model, startLayer = null, startPrompt = null }: {
  domain: string;
  model: string;
  startLayer?: string | null;
  startPrompt?: string | null;
}) {
  const isNew = model === "new";
  const qc = useQueryClient();
  const detail = useModel(domain, model);
  const inputs = useModelInputs(domain);
  const [spec, setSpecState] = useState<ModelSpec | null>(isNew ? newSpec(domain, startLayer, startPrompt) : null);
  const latest = useRef(spec); // the model at this moment, for work that ends after the page was drawn
  const edits = useRef<Promise<unknown>>(Promise.resolve()); // the last edit on its way from the Visual tab
  const suggested = useRef<ModelSpec | null>(null); // a build that PRISM made and nobody changed yet
  const [dirty, setDirty] = useState(false);
  const [step, setStep] = useState(0);
  const leftOut = useRef(new Set<string>()); // columns whose change starts no version, left out by PRISM (D214)
  const [tab, setTab] = useState(isNew ? "agent" : "visual");
  const [renamed, setRenamed] = useState<string | null>(null); // what happened to the SQL or the steps after a new short name
  const renames = useRef<Promise<void>>(Promise.resolve()); // new short names on their way to core, one after the other
  // What the page says about the last line drawn in the flow picture. It is shown while the joins are as they were then.
  const [flowSays, setFlowSays] = useState<{ text: string; bad: boolean; joins: string } | null>(null);
  const joinsNow = JSON.stringify(spec?.build.mapping?.joins ?? []);
  const [preview, setPreview] = useState<ModelPreview | null>(null);
  const [previewOf, setPreviewOf] = useState<string>("");
  const [keyText, setKeyText] = useState("");
  const [notes, setNotes] = useState<string[]>([]);
  const [earlier, setEarlier] = useState<ModelSpec | null>(null); // what a suggestion, the agent or a switch replaced (D197)
  const [modal, setModal] = useState<"data" | "sql" | "table" | "history" | null>(null);
  const [readers, setReaders] = useState<HistoryAbout | null>(null); // of a table that would start to keep old versions (D214)
  const [undo, setUndo] = useState<CheckChange[]>([]); // removed and rewritten checks, until the next save
  const rewrites = useCheckRewrites(domain);
  const busy = rewrites.ask.isPending; // the agent rewrites checks: nothing may change the model until it is done
  const [message, setMessage] = useState<{ tone: "good" | "bad"; text: string } | null>(null);
  const [testValues, setTestValues] = useState<Record<string, string>>({});

  const said = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (message?.tone === "bad") said.current?.scrollIntoView?.({ block: "center" }); // the buttons are also far below it
  }, [message]);

  const show = (s: ModelSpec) => {
    latest.current = withoutLinkInputs(s);
    setSpecState(latest.current);
  };
  useEffect(() => {
    // Only from a read made now: an agent build may have changed the model since this page last had it (D207).
    if (detail.data && detail.isFetchedAfterMount && !spec) {
      show(detail.data.spec);
      setEarlier(detail.data.earlier ?? null);
      setTab(TAB_OF[detail.data.spec.build.mode]);
      setStep(WIZARD_STEPS.length - 1); // an existing model opens on its review
    }
  }, [detail.data, detail.isFetchedAfterMount, spec]);
  useEffect(() => {
    if (spec) setKeyText(spec.key.join(", "));
  }, [spec?.key.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps

  const setSpec = (s: ModelSpec) => {
    show(s);
    setDirty(true);
    if (save.isError) save.reset(); // the message was about the old value
  };
  /** Put another build in the model and keep the one it replaces, so no click loses work. One is kept, so what is worth
   *  less does not take its place: a suggestion nobody changed, or a mapping whose SQL says the same. */
  const replaceBuild = (next: ModelSpec, how: "new" | "suggest" | "convert" | "back" = "new") => {
    const now = latest.current;
    const untouched = !!now && !!suggested.current && sameBuild(now, suggested.current);
    const keep = how === "back" || (how === "convert" ? !earlier : !untouched);
    if (now && hasBuild(now) && !sameBuild(now, next) && keep) setEarlier(now);
    suggested.current = how === "suggest" || (how === "convert" && untouched) ? next : null;
    setNotes([]);
    setSpec(next);
  };
  const picks = useMemo(() => [...(inputs.data?.objects ?? []), ...(inputs.data?.models ?? [])], [inputs.data]);
  const pickOf = (ref: string) => picks.find((p) => p.ref === ref);
  const columnsOf = (ref: string) => {
    const fromCatalog = pickOf(ref)?.columns.map((c) => c.name) ?? [];
    return fromCatalog.length ? fromCatalog : (preview?.inputs?.find((i) => i.ref === ref)?.columns ?? []);
  };
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["request", domain] }); // its request says that the saved model changed (D207)
    return qc.invalidateQueries({ queryKey: ["models", domain] });
  };

  const engines = useEngines();
  const [engine, setEngine] = useState<string | null>(null);
  const engineList = engines.data ?? [];
  const chosenEngine = engine ?? engineList.find((e) => e.default)?.value ?? "local";
  const spark = chosenEngine === "spark";
  const [liveLog, setLiveLog] = useState<{ id: string; engine: string; open: boolean } | null>(null);
  const [savedLog, setSavedLog] = useState<{ title: string; lines: LogLine[] } | null>(null);
  // A Spark preview or run gets a log id, so the live log window can follow it (D65, D66).
  const startLog = (kind: string) => {
    if (!spark) return undefined;
    const id = `${kind}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    setLiveLog({ id, engine: chosenEngine, open: true });
    return id;
  };

  const runPreview = useMutation({
    mutationFn: (s: ModelSpec) => api.previewModel(domain, forPreview(s), chosenEngine, startLog("preview"), testValues),
    onSuccess: (r, s) => {
      setPreview(r);
      setPreviewOf(previewed(s));
    },
  });
  const suggest = useMutation({
    mutationFn: () => api.suggestModel(domain, { model: spec?.model || "new_model", layer: spec?.layer ?? "base", inputs: spec?.inputs ?? [] }),
    onSuccess: (r) => {
      if (!latest.current) return;
      replaceBuild(withSuggestion(latest.current, r.spec), "suggest");
      setNotes(r.notes);
      setTab("visual");
    },
  });
  const save = useMutation({
    mutationFn: ({ spec: s, keepVersions }: { spec: ModelSpec; keepVersions?: boolean }) => api.saveModel(domain, s.model, s, earlier, keepVersions),
    onSuccess: (d, { spec: sent }) => {
      if (latest.current === sent) { // what was typed while it was saving stays, as an unsaved change
        setDirty(false);
        show(d.spec);
        setUndo([]);
      }
      if (earlier && !d.earlier) setMessage({ tone: "bad", text: "Draft saved. The earlier version is not complete, so it is kept only while this page is open." });
      else setMessage(d.build_error ? { tone: "bad", text: `Draft saved, but it does not build yet: ${d.build_error}` } : { tone: "good", text: "Draft saved." });
      refresh();
      if (isNew) window.location.hash = href.model(domain, d.spec.model);
    },
    onError: (e) => setMessage({ tone: "bad", text: plainError(e) }),
  });
  /** Save what is there after an edit that is still on its way. */
  const saveNow = () => void edits.current.then(async () => {
    const s = latest.current;
    if (!s) return;
    if (!isNew && keepsHistory(s) && detail.data && !keepsHistory(detail.data.spec)) {
      const about = await api.keepHistory(domain, s).catch(() => null); // the save itself says what is wrong
      if (about && about.rows > 0 && !about.keeps) {
        setReaders(about);
        setModal("history");
        return;
      }
    }
    save.mutate({ spec: s });
  });
  const publish = useMutation({
    mutationFn: () => api.publishModel(domain, model),
    onSuccess: (d) => {
      show(d.spec);
      setMessage({ tone: "good", text: `Published with ${d.target_columns.length} target columns. Run it to build the table.` });
      refresh();
    },
    onError: (e) => setMessage({ tone: "bad", text: plainError(e) }),
  });
  const run = useMutation({
    mutationFn: (allRows: boolean) => api.runModel(domain, model, chosenEngine, startLog("model"), testValues.business_date, allRows),
    onSuccess: (r) => {
      setMessage({ tone: r.status === "failed" ? "bad" : "good", text: r.message });
      refresh();
    },
    onError: (e) => setMessage({ tone: "bad", text: plainError(e) }),
  });
  const runs = detail.data?.runs ?? [];
  const engineOf = (r: { engine?: string }) => (r.engine?.startsWith("spark") ? "spark" : "local");
  // Each engine writes its own tables: show the table of the engine that last built it.
  const lastPassed = runs.find((r) => r.status === "passed");
  const dataEngine = lastPassed ? engineOf(lastPassed) : "local";
  const data = useModelData(domain, model, !isNew && !!lastPassed, dataEngine);

  // Entering Verify or Review runs the preview for the current spec, once per change.
  useEffect(() => {
    if (!spec || step < 3 || !spec.inputs.length || runPreview.isPending) return;
    if (previewOf !== previewed(spec)) runPreview.mutate(spec);
  }, [step, spec, previewOf]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!spec) return detail.error ? <ErrorState error={detail.error} /> : <PageSkeleton />;
  const status = isNew ? null : detail.data?.status;
  const validName = /^[a-z][a-z0-9_]*$/.test(spec.model);
  const ready = [validName, spec.inputs.length > 0, true, true, true];
  const reachable = (i: number) => ready.slice(0, i).every(Boolean);
  const tests = preview?.tests ?? [];
  const has = (t: ModelTestResult) => (t.kind === "example" ? (spec.tests.examples ?? []) : spec.tests.business).some((c) => c.name === t.name);
  const oldChecks = outOfDate(tests).filter(has);
  const change = (next: ModelSpec, more: CheckChange) => {
    setUndo([...undo, more]);
    setSpec(next);
  };
  const remove = (checks: ModelTestResult[]) => {
    const less = removeChecks(spec, checks);
    change(less.spec, { removed: less.removed, rewritten: [] });
  };
  const undoable = undoTitle(undo);
  const undoBox = undoable && (
    <Callout tone="info" icon={<History />} title={undoable} action={
      <Button size="sm" variant="outline" disabled={busy} onClick={() => { setSpec(undoChecks(spec, undo)); setUndo([]); }}><Undo2 /> Undo</Button>
    }>
      Press Save draft to keep this change.
    </Callout>
  );
  const failing = tests.filter((t) => t.status === "failed" || t.status === "error").length;
  const warned = tests.filter((t) => t.status === "warned").length;
  const targets = (dirty ? preview?.target_columns : undefined) ?? (spec.columns?.length ? spec.columns : undefined)
    ?? preview?.target_columns ?? detail.data?.target_columns ?? [];
  const current = WIZARD_STEPS[step];

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow={`${spec.layer} model`}
        title={
          <>
            <Mono className="text-2xl">{isNew ? spec.model || "New model" : spec.model}</Mono>
            {status && <Badge tone={MODEL_STATUS[status]?.tone}>{MODEL_STATUS[status]?.label}</Badge>}
            {dirty && <Badge tone="warn">Unsaved changes</Badge>}
          </>
        }
        description={spec.description || undefined}
        actions={
          <>
            {!isNew && (
              <Button variant="outline" asChild>
                <a href={href.requests(domain, { model: spec.model })} className="hover:no-underline" title="Start a request to change this model: the agent drafts the intent and spec for review">
                  <ClipboardList /> Change with a request
                </a>
              </Button>
            )}
            {!isNew && (
              <Button variant="outline" asChild>
                <a href={href.query(domain, { model: spec.model })} className="hover:no-underline" title="Query this model's table and its inputs (read-only SQL)">
                  <SquareTerminal /> Query data
                </a>
              </Button>
            )}
            {!isNew && (
              <Button variant="outline" asChild>
                <a href={href.lineage(domain, `${domain}.${spec.model}@${spec.layer}`)} className="hover:no-underline" title="Where its columns come from, and what uses them">
                  <GitBranch /> Lineage
                </a>
              </Button>
            )}
            {!isNew && (
              <Button variant="outline" asChild>
                <a href={href.glossary(domain, `${domain}.${spec.model}@${spec.layer}`)} className="hover:no-underline" title="What its columns mean, how sensitive they are, and which are critical">
                  <BookA /> Glossary
                </a>
              </Button>
            )}
            {!isNew && detail.data?.has_published && ["master", "mart"].includes(spec.layer) && !detail.data.live && targets.length > 0 && (
              <MakeLiveMart domain={domain} model={spec.model} keyColumns={spec.key} columns={targets} />
            )}
            <Button variant="outline" onClick={saveNow} disabled={busy || save.isPending || !validName || !spec.inputs.length}>
              <Save /> {save.isPending ? "Saving…" : "Save draft"}
            </Button>
          </>
        }
      />
      {!isNew && <AssetLock domain={domain} kind="model" name={model} />}
      {!isNew && detail.data?.live && <LiveBanner domain={domain} live={detail.data.live} draft={!detail.data.has_published} failed={runs[0]?.status === "failed" ? runs[0].message : undefined} />}
      {!isNew && <OpenRequestBanner domain={domain} model={spec.model} unsaved={dirty || busy || save.isPending} />}
      <Stepper current={step} reachable={(i) => !busy && reachable(i)} onGo={setStep} />
      {isNew && startPrompt && step < 2 && (
        <Callout tone="info" icon={<Sparkles />} title="The agent will draft this model from your words">
          <span className="italic">“{startPrompt}”</span> Name the model and pick its inputs; in Build the agent drafts the requirements,
          SQL and checks, and you review them.
        </Callout>
      )}
      {message && (
        <div ref={said} className="scroll-mt-20">
          <Callout tone={message.tone} icon={message.tone === "good" ? <CheckCircle2 /> : <XCircle />} title={message.text}
            action={<Button size="icon" variant="ghost" onClick={() => setMessage(null)} aria-label="Dismiss"><X /></Button>} />
        </div>
      )}

      {current.id === "target" && (
        <Step n={1} title="Target" description="The table this model builds.">
          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <Label>Model name</Label>
              <Input value={spec.model} onChange={(e) => setSpec({ ...spec, model: e.target.value })} disabled={!isNew} className="mt-1 font-mono" placeholder="settlement_entry" aria-label="Model name" />
              {isNew && spec.model && !validName && <p className="mt-1 text-xs text-danger">Use snake_case: lowercase letters, digits and underscores.</p>}
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label>Layer</Label>
                <NativeSelect value={spec.layer} onChange={(e) => setSpec(setLayer(spec, e.target.value as ModelSpec["layer"], isNew))} className="mt-1" aria-label="Layer">
                  <option value="base">base</option>
                  <option value="master">master</option>
                  <option value="mart">mart</option>
                </NativeSelect>
              </div>
              <div>
                <Label>Owner</Label>
                <Input value={spec.owner} onChange={(e) => setSpec({ ...spec, owner: e.target.value })} className="mt-1" aria-label="Owner" />
              </div>
            </div>
          </div>
          <MasterTypeField spec={spec} setSpec={setSpec} kept={!isNew && !!detail.data && keepsHistory(detail.data.spec)} />
          <SpeedFields allowUnset value={spec} errors={fieldErrors(save.error)} onChange={(v) => setSpec({ ...spec, ...v })} />
          <div>
            <Label>Description</Label>
            <Textarea value={spec.description ?? ""} onChange={(e) => setSpec({ ...spec, description: e.target.value })} className="mt-1" aria-label="Description" />
          </div>
        </Step>
      )}

      {current.id === "inputs" && (
        <Step n={2} title="Inputs" description="Catalog objects from any source system, or other models. The output has one row per row of the first input.">
          <div className="grid gap-5 lg:grid-cols-2">
            {/* The list to pick from is on the left and what is picked on the right (D222). */}
            <div className="space-y-2" role="group" aria-labelledby="inputs-catalog">
              <div id="inputs-catalog" className="text-sm font-medium">Catalog</div>
              <InputPicker picks={picks} spec={spec} onAdd={(p) => setSpec(addInput(spec, p))} />
            </div>
            <div className="space-y-2" role="group" aria-labelledby="inputs-selected">
              <div id="inputs-selected" className="text-sm font-medium">Selected ({spec.inputs.length})</div>
              <InputTray
                spec={spec}
                pickOf={pickOf}
                preview={preview}
                onRemove={(alias) => setSpec(removeInput(spec, alias))}
                onAlias={(i, alias) => {
                  const old = spec.inputs[i].alias;
                  const next = renameInput(spec, i, alias);
                  setSpec(next);
                  setRenamed(null);
                  if (spec.build.mode === "mapping" || !hasBuild(spec) || !old) return;
                  // The SQL and the steps are text that core reads, so core puts the new name there (D228). One name at a
                  // time: the next one is asked with the text that the one before gave.
                  const where = spec.build.mode === "sql" ? "SQL" : "steps";
                  renames.current = renames.current.then(async () => {
                    const sent = latest.current?.build;
                    if (!sent) return;
                    try {
                      const got = await api.renameModelInput(domain, sent, old, alias);
                      const now = latest.current;
                      const typed = !now || now.build !== sent; // the person changed the build in the meantime
                      if (got.changed && !typed) setSpec({ ...now, build: got.build });
                      setRenamed(got.notes.length ? got.notes.join(" ")
                        : !got.changed ? null
                        : typed ? `The ${where} changed in the meantime, so PRISM left it. Change ${old} to ${alias} there.`
                        : `The ${where} of the model now ${where === "SQL" ? "reads" : "read"} ${alias} where ${where === "SQL" ? "it" : "they"} read ${old}.`);
                    } catch {
                      setRenamed(`PRISM could not put ${alias} in the ${where} of the model. Change ${old} to ${alias} there.`);
                    }
                  });
                }}
                setSpec={setSpec}
              />
              {renamed && <p className="text-xs text-muted-foreground" role="status">{renamed}</p>}
            </div>
          </div>
        </Step>
      )}

      {current.id === "build" && (
        <Step n={3} title="Build" description="The agent writes the requirements, SQL and checks from your words. Review and correct them as a visual mapping, SQL or steps.">
          {notes.length > 0 && (
            <Callout tone="info" icon={<Wand2 />} title="Suggested from the inputs">
              <ul className="list-disc pl-4">{notes.map((n) => <li key={n}>{n}</li>)}</ul>
            </Callout>
          )}
          {earlier && (!sameBuild(earlier, spec) || earlier.key.join() !== spec.key.join()) && (
            <Callout tone="info" icon={<History />} title={`Your earlier ${BUILD_NAME[earlier.build.mode]} ${earlier.build.mode === "steps" ? "are" : "is"} kept`} action={
              <Button size="sm" variant="outline" onClick={() => {
                const back = bringBack(spec, earlier);
                replaceBuild(back, "back");
                setUndo([]); // the earlier model comes with its own checks
                setTab(TAB_OF[back.build.mode]);
              }}>
                <Undo2 /> Bring it back
              </Button>
            }>
              The model now uses the {BUILD_NAME[spec.build.mode]} below. Bringing the earlier one back keeps a copy of this one too.
            </Callout>
          )}
          <Tabs value={tab} onValueChange={setTab}>
            <TabsList>
              <TabsTrigger value="agent"><Sparkles /> Ask the agent</TabsTrigger>
              <span className="px-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground" aria-hidden>Review as</span>
              <TabsTrigger value="visual"><Workflow /> Visual</TabsTrigger>
              <TabsTrigger value="sql"><Code2 /> SQL</TabsTrigger>
              <TabsTrigger value="steps"><ListOrdered /> Steps</TabsTrigger>
            </TabsList>
            <TabsContent value="visual" className="pt-4">
              {spec.build.mode === "mapping" ? (
                <div className="space-y-5">
                  <ModelFlow spec={spec} says={flowSays && flowSays.joins === joinsNow ? flowSays : null} onLink={(from, to) => {
                    const keyOf = (ref: string) => pickOf(ref)?.key ?? [];
                    const made = joinByLine(spec, from, to, columnsOf, keyOf);
                    if (typeof made === "string") return setFlowSays({ text: made, bad: true, joins: joinsNow });
                    const joins = made.build.mapping?.joins ?? [];
                    const note = joins.length ? lineJoinNote(made, joins[joins.length - 1].input, keyOf) : null;
                    setSpec(made);
                    setFlowSays(note ? { text: note, bad: false, joins: JSON.stringify(joins) } : null);
                  }} />
                  <VisualBuilder spec={spec} setSpec={setSpec} columnsOf={columnsOf} keyOf={(ref) => pickOf(ref)?.key ?? []} onSuggest={() => suggest.mutate()} suggesting={suggest.isPending} />
                </div>
              ) : (
                <SqlVisual domain={domain} spec={spec} latest={() => latest.current ?? spec} setSpec={setSpec} onEdit={(edit) => { edits.current = edit; }}
                  columnsOf={columnsOf} onSuggest={() => suggest.mutate()} suggesting={suggest.isPending} />
              )}
            </TabsContent>
            <TabsContent value="sql" className="pt-4">
              <SqlEditor spec={spec} setSpec={setSpec} onConvert={(s) => replaceBuild(s, "convert")} columnsOf={columnsOf} compiled={preview?.sql ?? detail.data?.sql} />
            </TabsContent>
            <TabsContent value="steps" className="pt-4">
              <StepsBuilder spec={spec} setSpec={spec.build.mode === "steps" ? setSpec : replaceBuild} preview={preview} onVerify={() => runPreview.mutate(spec)} verifying={runPreview.isPending} />
            </TabsContent>
            <TabsContent value="agent" className="pt-4">
              <AgentPanel
                domain={domain}
                spec={spec}
                onApply={(r) => {
                  const next = { ...r.spec, model: spec.model, ...ownSettings(spec, r.spec.inputs) };
                  replaceBuild(next);
                  setPreview(r.preview);
                  setPreviewOf(previewed(next));
                  setTab(TAB_OF[next.build.mode]);
                }}
              />
            </TabsContent>
          </Tabs>
          <ErrorState error={suggest.error} />
          {(spec.build.mode === "steps" || (spec.params?.length ?? 0) > 0) && (
            <div className="border-t pt-4"><ParamsEditor spec={spec} setSpec={setSpec} testValues={testValues} setTestValues={setTestValues} /></div>
          )}
        </Step>
      )}

      {current.id === "verify" && (
        <Step
          n={4}
          title="Verify"
          description={
            spark
              ? "Runs the SQL in Spark SQL on the Spark tables (test data where an input has none). Nothing is written."
              : "Runs locally with DuckDB on the inputs' test data. Nothing is written."
          }
          actions={
            <div className="flex items-center gap-2">
              <EngineSelect engines={engineList} value={chosenEngine} onChange={setEngine} disabled={busy || runPreview.isPending} />
              {liveLog && !liveLog.open && (
                <Button size="sm" variant="ghost" onClick={() => setLiveLog({ ...liveLog, open: true })}><FileText /> Log</Button>
              )}
              <Button size="sm" onClick={() => runPreview.mutate(spec)} disabled={busy || runPreview.isPending || !spec.inputs.length}>
                <FlaskConical /> {runPreview.isPending ? (spark ? "Running on Spark…" : "Running…") : "Run tests again"}
              </Button>
            </div>
          }
        >
          <fieldset disabled={busy} className="grid gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
            <div>
              <Label>Key (columns that identify a row)</Label>
              <Input
                value={keyText}
                onChange={(e) => setKeyText(e.target.value)}
                onBlur={() => setSpec({ ...spec, key: parseKey(keyText) })}
                className="mt-1 font-mono text-xs"
                placeholder="journal_id, line_number"
                aria-label="Key columns"
              />
            </div>
            <div>
              <Label>Business rules: checks every output row must pass. Warn only lets the run go on.</Label>
              <div className="mt-1"><RulesEditor spec={spec} setSpec={setSpec} /></div>
            </div>
          </fieldset>
          {!preview?.ok && undoBox}
          <ErrorState error={runPreview.error} />
          {runPreview.isPending && !preview && <p className="text-sm text-muted-foreground">Running the model on the test data…</p>}
          {preview && !preview.ok && <PreviewError preview={preview} />}
          {preview?.ok && (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <Summary label="Input rows" value={(preview.inputs ?? []).map((i) => i.rows).join(" + ")} />
                <Summary label="Output rows" value={preview.row_count} />
                <Summary label="Tests passed" value={`${tests.length - failing - warned} of ${tests.length}`} tone={failing ? "bad" : warned ? "warn" : "good"} />
                <Summary label="Warnings" value={(preview.warnings?.length ?? 0) + warned} tone={preview.warnings?.length || warned ? "warn" : "good"} />
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {preview.inputs?.map((i) => (
                  <span key={i.alias} className="inline-flex items-center gap-1.5 rounded-md border px-2 py-1">
                    <Mono className="text-xs">{i.alias}</Mono> {i.rows} rows <SourceBadge source={i.source} />
                  </span>
                ))}
                <span className="ml-auto flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => setModal("data")}><Table2 /> View output data</Button>
                  <Button size="sm" variant="outline" onClick={() => setModal("sql")}><Code2 /> View SQL</Button>
                </span>
              </div>
              {preview.warnings?.map((w) => (
                <Callout key={w.kind + w.input} tone="warn" icon={<AlertTriangle />} title={warningTitle(w.kind)}>
                  {w.message}
                </Callout>
              ))}
              <OutOfDateChecks rewrites={rewrites} spec={spec} checks={oldChecks} params={testValues} requestHref={isNew ? null : href.requests(domain, { model: spec.model })} onRemove={remove} onChange={change} />
              {undoBox}
              <TestsList tests={tests} onRemove={remove} busy={busy} />
            </div>
          )}
        </Step>
      )}

      {current.id === "publish" && (
        <Step n={5} title="Review and publish" description="Check the target columns, save, publish, then run locally to build the Iceberg table.">
          <div className="grid gap-3 md:grid-cols-5">
            <Summary label="Layer" value={<span className="capitalize">{spec.layer}</span>} />
            <Summary label="Latency" value={speedLabel(spec.freshness_tier)} tone={spec.freshness_tier ? undefined : "warn"} />
            <Summary label="Inputs" value={spec.inputs.length} />
            <Summary label="Built with" value={spec.build.mode === "sql" ? "SQL" : spec.build.mode === "steps" ? `${spec.build.steps?.length ?? 0} steps` : "Visual mapping"} />
            <Summary label="Key" value={<Mono className="text-sm">{spec.key.join(", ") || "none"}</Mono>} />
          </div>
          <LoadForm spec={spec} setSpec={setSpec} />
          <KeepHistory domain={domain} spec={spec} setSpec={setSpec} columns={targets} leftOut={detail.data?.has_published ? undefined : leftOut} />
          <CodeColumns domain={domain} spec={spec} setSpec={setSpec} columns={targets} />
          <KeysAndLinks domain={domain} spec={spec} setSpec={setSpec} columns={targets} />
          {!spec.inputs.some((i) => i.read === "live") && <ChangedRows domain={domain} spec={spec} setSpec={setSpec} saved={!isNew && !dirty} check={detail.data?.changed_check} onChecked={refresh} />}
          {spec.load?.pattern === "merge" && (
            <div className="rounded-lg border p-4">
              <TableFormatField domain={domain} kind="model" name={spec.model} value={spec.load.table_format ?? 2}
                onChange={(table_format) => setSpec({ ...spec, load: { ...spec.load!, table_format } })} />
            </div>
          )}
          <ModelDayCheck domain={domain} spec={spec} setSpec={setSpec} columnsOf={columnsOf} tableColumns={targets.map((c) => c.name)} />
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <div className="text-sm font-medium">Target columns ({targets.length})</div>
              <Button size="sm" variant="ghost" onClick={() => setModal("sql")}><Code2 /> View SQL</Button>
            </div>
            <TargetColumnsTable columns={targets} keyCols={spec.key} />
          </div>
          {failing > 0 && (
            <Callout tone="bad" icon={<XCircle />} title={`${failing} test${failing > 1 ? "s" : ""} fail on the test data`}>
              A run stops before writing while an active test fails. See the Verify step.
            </Callout>
          )}
          <div className="flex flex-wrap items-center gap-2 border-t pt-4">
            <Button variant="outline" onClick={saveNow} disabled={busy || save.isPending || !validName || !spec.inputs.length}>
              <Save /> Save draft
            </Button>
            <Button variant="outline" onClick={() => publish.mutate()} disabled={isNew || dirty || status !== "draft" || publish.isPending || !!detail.data?.publish_blocked} title={detail.data?.publish_blocked ?? undefined}>
              <Rocket /> {publish.isPending ? "Publishing…" : "Publish"}
            </Button>
            <EngineSelect engines={engineList} value={chosenEngine} onChange={setEngine} disabled={run.isPending} />
            <Button onClick={() => run.mutate(false)} disabled={isNew || dirty || run.isPending}>
              <Play /> {run.isPending ? (spark ? "Running on Spark…" : "Running…") : spark ? "Run on Spark" : "Run locally"}
            </Button>
            {spec.load?.rebuild === "changed" && (
              <Button variant="outline" onClick={() => run.mutate(true)} disabled={isNew || dirty || run.isPending} title="Builds the whole table again, and says how many rows were wrong">
                Build all rows now
              </Button>
            )}
            <span className="text-xs text-muted-foreground">
              {detail.data?.publish_blocked ? detail.data.publish_blocked : isNew ? "Save the draft first." : dirty ? "Save your changes before publishing or running." : status === "draft" ? "Publish makes this the version that runs." : "Run builds the table from the saved spec."}
            </span>
          </div>
          {!isNew && detail.data?.has_published && keepsHistory(detail.data.spec) && (
            <FillHistory domain={domain} model={model} engine={chosenEngine} oldVersions={dataEngine === chosenEngine ? data.data?.old_versions ?? 0 : 0}
              blocked={run.isPending ? "Wait until the run has ended." : dirty ? "Save your changes first, or leave them out." : undefined} onDone={refresh} />
          )}
          {!isNew && runs.length > 0 && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="text-sm font-medium">Runs</div>
                {data.data && data.data.total + (data.data.old_versions ?? 0) > 0 && (
                  <div className="flex gap-2">
                    <Button size="sm" variant="outline" onClick={() => setModal("table")}><Database /> View {data.data.table} ({data.data.total} rows)</Button>
                    <Button size="sm" variant="outline" asChild>
                      <a href={href.query(domain, { model: spec.model })} className="hover:no-underline"><SquareTerminal /> Open in query</a>
                    </Button>
                  </div>
                )}
              </div>
              <ul className="divide-y rounded-lg border text-sm">
                {runs.slice(0, 5).map((r) => (
                  <li key={r.run_id} className="flex flex-wrap items-start gap-3 px-3 py-2">
                    <Badge tone={r.status === "passed" ? "good" : r.status === "skipped" ? "muted" : "bad"}>{r.status}</Badge>
                    {r.audit && <Badge tone={r.audit.status === "passed" ? "info" : "bad"} title="Write, audit, publish">{r.audit.status === "passed" ? "audited" : "audit failed"}</Badge>}
                    {r.built && <BuiltBadge built={r.built} />}
                    <RunMessage message={r.message} />
                    <EngineBadge engine={r.engine ?? "local"} />
                    <span className="text-xs text-muted-foreground">{formatTime(r.finished)} · {r.spec_status}</span>
                    {r.log && r.log.length > 0 && (
                      <Button size="sm" variant="ghost" onClick={() => setSavedLog({ title: `Run log · ${r.run_id}`, lines: r.log ?? [] })}>
                        <FileText /> Log
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {!isNew && <ModelDomainRepoPanel domain={domain} model={model} publishable={!!detail.data?.has_published} blocked={detail.data?.publish_blocked} />}
        </Step>
      )}

      <div className="flex items-center justify-between">
        <Button variant="outline" onClick={() => setStep(step - 1)} disabled={busy || step === 0}>
          <ArrowLeft /> Back
        </Button>
        {step < WIZARD_STEPS.length - 1 && (
          <Button onClick={() => setStep(step + 1)} disabled={busy || !ready[step]}>
            Next: {WIZARD_STEPS[step + 1].title} <ArrowRight />
          </Button>
        )}
      </div>

      {modal === "data" && preview?.ok && (
        <Modal title={`Output data: first ${preview.rows?.length ?? 0} of ${preview.row_count} rows`} onClose={() => setModal(null)}>
          <DataTable columns={(preview.columns ?? []).map((c) => c.name)} rows={preview.rows ?? []} />
        </Modal>
      )}
      {modal === "sql" && (
        <Modal title="Model SQL" onClose={() => setModal(null)}>
          <SqlBlock sql={preview?.sql ?? detail.data?.sql ?? (spec.build.mode === "sql" ? (spec.build.sql ?? "") : "")} />
          {preview?.engine_sql && (
            <div className="mt-4 space-y-2">
              <div className="text-sm font-medium">As run in Spark SQL</div>
              <SqlBlock sql={preview.engine_sql} />
            </div>
          )}
        </Modal>
      )}
      {modal === "table" && data.data && (
        <Modal title={`${data.data.table}: ${data.data.total} rows`} onClose={() => setModal(null)}>
          <ModelRows domain={domain} spec={spec} data={data.data} engine={dataEngine} />
        </Modal>
      )}
      {modal === "history" && readers && (
        <Modal title="Keep the old versions of this table?" onClose={() => setModal(null)}>
          <ConfirmHistory table={`${spec.layer}.${spec.model}`} about={readers} onClose={() => setModal(null)} onSave={() => {
            setModal(null);
            if (latest.current) save.mutate({ spec: latest.current, keepVersions: true });
          }} />
        </Modal>
      )}
      {liveLog?.open && (
        <LiveRunLog logId={liveLog.id} engine={liveLog.engine} onClose={() => setLiveLog({ ...liveLog, open: false })} />
      )}
      {savedLog && (
        <Modal title={savedLog.title} onClose={() => setSavedLog(null)}>
          <LogLines lines={savedLog.lines} />
        </Modal>
      )}
    </div>
  );
}

/** Local (DuckDB) or Spark (Spark SQL on the Spark Iceberg tables); Spark is offered once it is set up (D64, D66). */
function EngineSelect({
  engines,
  value,
  onChange,
  disabled,
}: {
  engines: EngineOption[];
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
}) {
  if (engines.length < 2) return null;
  const current = engines.find((e) => e.value === value);
  return (
    <NativeSelect
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      aria-label="Engine"
      title={current?.available ? current.detail || current.label : current?.reason}
      className="w-40"
    >
      {engines.map((e) => (
        <option key={e.value} value={e.value} disabled={!e.available} title={e.available ? e.label : e.reason}>
          Engine: {e.value === "local" ? "Local" : "Spark"}
          {e.available ? "" : " (not set up)"}
        </option>
      ))}
    </NativeSelect>
  );
}

function PreviewError({ preview }: { preview: ModelPreview }) {
  return (
    <Callout tone="bad" icon={<XCircle />} title="The model does not build">
      {preview.error}
      {preview.errors.length > 0 && (
        <ul className="mt-1 list-disc pl-4">{preview.errors.map((e) => <li key={e.path + e.message}><Mono>{e.path}</Mono>: {e.message}</li>)}</ul>
      )}
    </Callout>
  );
}


/** A model a request is building or changing points back to that request, where its change report and tests are. */
function OpenRequestBanner({ domain, model, unsaved }: { domain: string; model: string; unsaved: boolean }) {
  const qc = useQueryClient();
  // Takes the saved model into its request with no agent build, then opens the request (D207).
  const use = useMutation({
    mutationFn: (id: string) => requestsApi.useModel(domain, id),
    onSuccess: (req) => {
      qc.setQueryData(["request", domain, req.id], req);
      void qc.invalidateQueries({ queryKey: ["requests", domain] });
      window.location.hash = href.request(domain, req.id);
    },
  });
  const list = useQuery({ queryKey: ["requests", domain, "model", model], queryFn: () => requestsApi.list(domain, model), retry: false });
  const all = Array.isArray(list.data) ? list.data : [];
  const open = all.filter((r) => r.stage !== "live" && ["build", "verify", "review"].includes(r.stage));
  if (!open.length) {
    // The request that last published this model: the version shown here is the one it approved.
    const live = all.filter((r) => r.live).sort((a, b) => (b.live!.time > a.live!.time ? 1 : -1))[0];
    if (!live) return null;
    return (
      <Callout
        tone="good"
        icon={<ClipboardList />}
        title={`Published by ${live.id}: ${live.title}`}
        action={
          <Button size="sm" variant="outline" asChild>
            <a href={href.request(domain, live.id)} className="hover:no-underline">
              Open {live.id} <ArrowRight />
            </a>
          </Button>
        }
      >
        Version {live.live!.version ?? "?"} approved by {live.live!.by}. Its intent, spec, test record and review are on the request.
      </Callout>
    );
  }
  const r = open[0];
  const takes = r.stage === "build" || r.stage === "verify";
  return (
    <>
    {use.isPending && (
      // The page stays closed for changes until the request has taken in the saved model.
      <div className="fixed inset-0 z-50 m-0! flex items-center justify-center bg-black/50 p-4" role="dialog" aria-modal="true" aria-label={`Using this model in ${r.id}`}>
        <div className="w-full max-w-lg space-y-2 rounded-xl border bg-background p-5 text-sm shadow-2xl" role="status">
          <div className="text-base font-semibold">Using this model in {r.id}…</div>
          <p>PRISM runs the request's tests on the saved model. No agent build runs, so the SQL stays as it is. This can take a minute. Then {r.id} opens.</p>
        </div>
      </div>
    )}
    <Callout
      tone="info"
      icon={<ClipboardList />}
      title={`${r.id} is ${r.model ? "changing" : "building"} this model (stage: ${r.stage_title}).`}
      action={
        <div className="flex flex-wrap justify-end gap-2">
          {takes && (
            <Button size="sm" onClick={() => use.mutate(r.id)} disabled={unsaved || use.isPending} title={unsaved ? "Save the draft first" : undefined}>
              <Check /> Use this model in {r.id}
            </Button>
          )}
          <Button size="sm" variant="outline" asChild>
            <a href={href.request(domain, r.id)} className="hover:no-underline">
              Back to {r.id} <ArrowRight />
            </a>
          </Button>
        </div>
      }
    >
      {takes ? (
        <>
          Did you change the model here? {unsaved ? "Save the draft first. Then press" : "Press"} <strong>Use this model in {r.id}</strong> to go on there. No agent build runs, and the SQL stays as you saved it.
        </>
      ) : (
        "What changed, who reads this model and every test with its acceptance line are on the request."
      )}
      {use.error && <div className="mt-2"><ErrorState error={use.error} stripStatus /></div>}
    </Callout>
    </>
  );
}
