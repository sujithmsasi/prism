// What the end of day check compares for a model (D208). Core proposes the lines from the model's SQL, and says which
// values in it the data does not have; this form shows them, and keeps the lines that the person accepts.
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, Check, Pencil, Plus, Wand2, X } from "lucide-react";
import { useState } from "react";
import { api, type CheckLine, type ModelSpec, type ProposedLine } from "@/api";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";

const and = (values: string[]) => (values.length > 1 ? `${values.slice(0, -1).join(", ")} and ${values[values.length - 1]}` : (values[0] ?? ""));

export function ModelDayCheck({ domain, spec, setSpec, columnsOf, tableColumns }: {
  domain: string;
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  columnsOf: (ref: string) => string[];
  tableColumns: string[];
}) {
  const lines = spec.day_check?.lines ?? [];
  const [open, setOpen] = useState<number | null>(null);
  const keep = (next: CheckLine[]) => setSpec({ ...spec, day_check: next.length ? { lines: next } : null });
  const ask = useMutation({ mutationFn: () => api.dayCheckLines(domain, spec) });
  const waiting = ask.data?.lines.filter((p) => !lines.some((ln) => ln.name === p.line.name)) ?? [];
  const add = () => {
    const taken = lines.map((ln) => ln.name);
    let n = lines.length + 1;
    while (taken.includes(`line_${n}`)) n += 1;
    keep([...lines, { name: `line_${n}`, input: spec.inputs[0].alias, input_value: "COUNT(*)", table_value: "COUNT(*)" }]);
    setOpen(lines.length);
  };
  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-64 flex-1">
          <div className="text-sm font-medium">End of day check</div>
          <p className="text-xs text-muted-foreground">
            Each line has two numbers that must be the same. One is from an input, and one is from the table of this model.
          </p>
        </div>
        <Button size="sm" variant="outline" onClick={() => ask.mutate()} disabled={ask.isPending || !spec.inputs.length}>
          <Wand2 /> {ask.isPending ? "Reading the SQL…" : "Propose lines"}
        </Button>
        <Button size="sm" variant="outline" onClick={add} disabled={!spec.inputs.length}><Plus /> Add a line</Button>
      </div>

      {lines.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {lines.map((line, n) => (
            <li key={n} className="space-y-3 p-3">
              <div className="flex flex-wrap items-start gap-3">
                <div className="min-w-48 flex-1 space-y-1">
                  <Mono className="font-medium">{line.name}</Mono>
                  <BothSides line={line} />
                </div>
                <Button size="sm" variant="ghost" aria-expanded={open === n} onClick={() => setOpen(open === n ? null : n)}>{open === n ? <><Check /> Done</> : <><Pencil /> Change</>}</Button>
                <Button size="icon" variant="ghost" aria-label={`Remove line ${line.name}`} onClick={() => { keep(lines.filter((_, i) => i !== n)); setOpen(null); }}><X /></Button>
              </div>
              {open === n && (
                <LineFields line={line} spec={spec} columnsOf={columnsOf} tableColumns={tableColumns}
                  onChange={(next) => keep(lines.map((ln, i) => (i === n ? next : ln)))} />
              )}
            </li>
          ))}
        </ul>
      )}

      <ErrorState error={ask.error} />
      {ask.data && (
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-3">
            <div className="text-sm font-medium">{waiting.length ? "Proposed from the SQL of this model" : ask.data.lines.length ? "All proposed lines are added" : "PRISM found no line to propose"}</div>
            {waiting.length > 1 && <Button size="sm" variant="outline" onClick={() => keep([...lines, ...waiting.map((p) => p.line)])}><Plus /> Add all {waiting.length}</Button>}
          </div>
          {waiting.map((p, n) => <Proposal key={p.line.name} proposed={p} said={waiting.slice(0, n).flatMap((x) => x.codes)} onAdd={() => keep([...lines, p.line])} />)}
          {ask.data.left_out.length > 0 && (
            <ul className="space-y-0.5 text-xs text-muted-foreground">
              {ask.data.left_out.map((x) => <li key={x.column}>No line for <Mono className="text-xs">{x.column}</Mono>. {x.reason}</li>)}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function BothSides({ line }: { line: CheckLine }) {
  return (
    <div className="space-y-0.5 text-xs text-muted-foreground">
      <div>In <Mono className="text-xs">{line.input}</Mono>: <Mono className="break-words text-xs text-foreground">{line.input_value}</Mono>{line.input_where && <> where <Mono className="text-xs text-foreground">{line.input_where}</Mono></>}</div>
      <div>In this table: <Mono className="break-words text-xs text-foreground">{line.table_value}</Mono>{line.by && <>, for each <Mono className="text-xs text-foreground">{line.by.table}</Mono></>}{!!line.tolerance && `, up to ${line.tolerance} apart`}</div>
    </div>
  );
}

/** `said`: what the lines above already explain, so here one short line is enough. */
function Proposal({ proposed, said, onAdd }: { proposed: ProposedLine; said: ProposedLine["codes"]; onAdd: () => void }) {
  const { line, codes, notes } = proposed;
  const again = (c: ProposedLine["codes"][number]) => said.some((x) => x.column === c.column && x.value === c.value);
  return (
    <div className="space-y-2 rounded-lg border border-dashed p-3">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-48 flex-1 space-y-1">
          <Mono className="font-medium">{line.name}</Mono>
          <BothSides line={line} />
        </div>
        <Button size="sm" onClick={onAdd} aria-label={`Add line ${line.name}`}><Plus /> Add</Button>
      </div>
      {codes.map((c) => again(c) ? (
        <p key={c.column + c.value} className="flex items-center gap-1.5 text-xs text-warning">
          <AlertTriangle className="size-3.5 shrink-0" /> {c.value} is not a value of {c.column} here too.{c.used && ` PRISM wrote ${c.used}.`}
        </p>
      ) : (
        <Callout key={c.column + c.value} tone="warn" icon={<AlertTriangle />} title={`${c.value} is not a value of ${c.column}`}>
          The data has {and(c.found)}. {c.used
            ? `PRISM wrote ${c.used} in this line. If that is right, correct the SQL of the model too.`
            : `The line still has ${c.value}, as in the SQL of the model. Check it.`}
        </Callout>
      ))}
      {notes.map((n) => <p key={n} className="flex items-start gap-1.5 text-xs text-warning"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> {n}</p>)}
    </div>
  );
}

function LineFields({ line, spec, columnsOf, tableColumns, onChange }: {
  line: CheckLine;
  spec: ModelSpec;
  columnsOf: (ref: string) => string[];
  tableColumns: string[];
  onChange: (next: CheckLine) => void;
}) {
  const inputColumns = columnsOf(spec.inputs.find((i) => i.alias === line.input)?.ref ?? "");
  const split = (column: string) => {
    if (!column) return onChange({ ...line, by: null });
    onChange({ ...line, by: { table: column, input: inputColumns.includes(column) ? column : (line.by?.input ?? inputColumns[0] ?? column) } });
  };
  return (
    <div className="grid gap-3 md:grid-cols-2">
      <div>
        <Label>Name</Label>
        <Input value={line.name} onChange={(e) => onChange({ ...line, name: e.target.value })} className="mt-1 font-mono text-xs" aria-label="Name of the line" />
      </div>
      <div>
        <Label>Input</Label>
        <NativeSelect value={line.input} onChange={(e) => onChange({ ...line, input: e.target.value, by: null })} className="mt-1" aria-label="Input of the line">
          {spec.inputs.map((i) => <option key={i.alias} value={i.alias}>{i.ref} as {i.alias}</option>)}
        </NativeSelect>
      </div>
      <div>
        <Label>Number from the input</Label>
        <Textarea value={line.input_value} rows={3} onChange={(e) => onChange({ ...line, input_value: e.target.value })} className="mt-1 font-mono text-xs" aria-label="Number from the input" />
      </div>
      <div>
        <Label>Number from this table</Label>
        <Textarea value={line.table_value} rows={3} onChange={(e) => onChange({ ...line, table_value: e.target.value })} className="mt-1 font-mono text-xs" aria-label="Number from this table" />
      </div>
      <div>
        <Label>Only these rows of the input</Label>
        <Input value={line.input_where ?? ""} onChange={(e) => onChange({ ...line, input_where: e.target.value || null })} className="mt-1 font-mono text-xs" placeholder="All rows, or status = 'open'" aria-label="Only these rows of the input" />
      </div>
      <div>
        <Label>Difference that is still the same</Label>
        <Input type="number" min={0} step="any" value={line.tolerance || ""} onChange={(e) => onChange({ ...line, tolerance: Number(e.target.value) || 0 })} className="mt-1 text-xs" placeholder="0" aria-label="Difference that is still the same" />
      </div>
      <div>
        <Label>One result for each</Label>
        <NativeSelect value={line.by?.table ?? ""} onChange={(e) => split(e.target.value)} className="mt-1" aria-label="One result for each">
          <option value="">One result for all rows</option>
          {tableColumns.map((c) => <option key={c} value={c}>{c}</option>)}
        </NativeSelect>
      </div>
      {line.by && (
        <div>
          <Label>The same column in the input</Label>
          <NativeSelect value={line.by.input} onChange={(e) => onChange({ ...line, by: { ...line.by!, input: e.target.value } })} className="mt-1" aria-label="The same column in the input">
            {[...new Set([line.by.input, ...inputColumns])].map((c) => <option key={c} value={c}>{c}</option>)}
          </NativeSelect>
        </div>
      )}
    </div>
  );
}
