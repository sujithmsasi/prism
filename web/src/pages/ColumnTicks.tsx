// Choose the columns of a visual mapping with ticks (D224): each input with its columns, all or none of an input in one
// click, and a search. A tick only adds or removes a plain copy of a column. Worked-out columns and totals stay.
import { useState } from "react";
import type { ModelSpec } from "@/api";
import { Mono } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { isTicked, tickAll, tickColumn } from "./modelEdit";

export function ColumnTicks({ spec, setSpec, columnsOf }: { spec: ModelSpec; setSpec: (s: ModelSpec) => void; columnsOf: (ref: string) => string[] }) {
  const [q, setQ] = useState("");
  const m = spec.build.mapping;
  if (!m || !spec.inputs.length) return null;
  const read = new Set([m.primary, ...m.joins.map((j) => j.input)]);
  const inputs = spec.inputs.map((i) => ({ ...i, columns: columnsOf(i.ref) }));
  const chosen = (alias: string, columns: string[]) => columns.filter((c) => isTicked(m, alias, c)).length;
  const all = inputs.reduce((n, i) => n + i.columns.length, 0);
  const picked = inputs.reduce((n, i) => n + chosen(i.alias, i.columns), 0);
  return (
    <div role="group" aria-label="Choose columns" className="space-y-2 rounded-lg border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-sm font-medium">Choose columns</div>
          <div className="text-xs text-muted-foreground">{picked} of {all} columns chosen</div>
        </div>
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search columns…" className="h-8 w-56" aria-label="Search columns" />
      </div>
      <div className="grid gap-3" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(15rem, 1fr))" }}>
        {inputs.map((i) => {
          const joined = read.has(i.alias);
          const shown = i.columns.filter((c) => !q.trim() || c.toLowerCase().includes(q.trim().toLowerCase()));
          return (
            <div key={i.alias} className="min-w-0 rounded-md border bg-muted/30 p-2">
              <div className="flex items-center gap-2">
                <div className="min-w-0 flex-1">
                  <div className="truncate" title={`${i.alias} (${i.ref})`}><Mono className="text-sm font-medium">{i.alias}</Mono> <span className="text-xs text-muted-foreground">({i.ref})</span></div>
                  <div className="truncate text-xs text-muted-foreground">{joined ? `${chosen(i.alias, i.columns)} of ${i.columns.length} chosen` : chosen(i.alias, i.columns) ? `${i.alias} is not joined. Join it, or take its columns out.` : `Join ${i.alias} first. Then its columns can be chosen.`}</div>
                </div>
                <Button size="sm" variant="ghost" disabled={!joined} onClick={() => setSpec(tickAll(spec, i.alias, i.columns, true))} aria-label={`All columns of ${i.alias}`}>All</Button>
                <Button size="sm" variant="ghost" disabled={!chosen(i.alias, i.columns)} onClick={() => setSpec(tickAll(spec, i.alias, i.columns, false))} aria-label={`No columns of ${i.alias}`}>None</Button>
              </div>
              <ul className="mt-1 max-h-48 space-y-0.5 overflow-auto">
                {shown.map((c) => (
                  <li key={c}>
                    <label className="flex items-center gap-2 rounded px-1 py-0.5 font-mono text-xs hover:bg-muted">
                      <input type="checkbox" checked={isTicked(m, i.alias, c)} disabled={!joined && !isTicked(m, i.alias, c)} onChange={(e) => setSpec(tickColumn(spec, i.alias, c, e.target.checked))} aria-label={`${i.alias}.${c}`} />
                      <span className="truncate" title={c}>{c}</span>
                    </label>
                  </li>
                ))}
                {shown.length === 0 && <li className="px-1 py-1 text-xs text-muted-foreground">No column has this in its name.</li>}
              </ul>
            </div>
          );
        })}
      </div>
    </div>
  );
}
