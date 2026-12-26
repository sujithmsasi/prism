// Columns of a model that a code list fills: the standard value for a code of the source (D218).
import { useQuery } from "@tanstack/react-query";
import { ListChecks, Trash2 } from "lucide-react";
import { api, type CodeColumn, type CodeListBrief, type ModelSpec, type OutputColumn } from "@/api";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { addCode, setCode } from "@/pages/modelEdit";
import { href } from "@/router";

/** Texts and numbers with exact digits. A time or a double is no code. */
const canBeCode = (type: string) => /^(string|varchar|date|tinyint|smallint|int|integer|bigint|long|decimal)/.test(type);

export function CodeColumns({ domain, spec, setSpec, columns }: {
  domain: string;
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  columns: OutputColumn[];
}) {
  const codes = spec.codes ?? [];
  // The columns that PRISM adds are no columns of the source
  const added = [...codes.map((c) => c.column), spec.surrogate_key, ...(spec.links ?? []).flatMap((k) => [k.column, `${k.column}_version`])];
  const own = columns.filter((c) => !added.includes(c.name));
  const lists = useQuery({ queryKey: ["domain", domain, "code-lists"], queryFn: () => api.codeLists(domain), retry: false });
  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div>
        <div className="text-sm font-medium">Columns from code lists ({codes.length})</div>
        <p className="text-xs text-muted-foreground">
          A code list says what each code of a source means, for example R is a refund. PRISM adds a column with the standard value. A code that is not in the list gets a blank, and the run gives a warning.
        </p>
      </div>
      {codes.map((use, i) => (
        <CodeForm key={i} domain={domain} use={use} list={lists.data?.find((l) => l.list === use.list)} known={lists.isSuccess} columns={own.filter((c) => canBeCode(c.type)).map((c) => c.name)}
          onChange={(change) => setSpec(setCode(spec, i, change))} onRemove={() => setSpec({ ...spec, codes: codes.filter((_, n) => n !== i) })} />
      ))}
      <ErrorState error={lists.error} />
      {lists.isSuccess && (lists.data.length ? (
        <NativeSelect value="" className="w-96" aria-label="Add a column from a code list" onChange={(e) => {
          const list = lists.data.find((l) => l.list === e.target.value)!;
          setSpec(addCode(spec, list.list, list.published ?? [], columns.map((c) => c.name)));
        }}>
          <option value="">+ Add a column from a code list…</option>
          {lists.data.map((l) => <option key={l.list} value={l.list} disabled={!l.published}>{l.list}{l.published ? "" : ": not published yet"}</option>)}
        </NativeSelect>
      ) : <p className="text-xs text-muted-foreground">This domain has no code list yet. <a href={href.codeLists(domain)}>Make one on the Code lists page</a>.</p>)}
    </div>
  );
}

function CodeForm({ domain, use, list, known, columns, onChange, onRemove }: {
  domain: string;
  use: CodeColumn;
  list?: CodeListBrief;
  known: boolean;
  columns: string[];
  onChange: (change: Partial<CodeColumn>) => void;
  onRemove: () => void;
}) {
  const systems = list?.published ?? [];
  const withOwn = (choices: string[], own: string) => (own && !choices.includes(own) ? [...choices, own] : choices);
  return (
    <div className="space-y-3 rounded-lg border bg-card p-3" role="group" aria-label={`Column from ${use.list}`}>
      <div className="flex items-center gap-2 text-sm">
        <ListChecks className="size-4 text-muted-foreground" />
        <a href={href.codeLists(domain, use.list)}><Mono className="font-medium">{use.list}</Mono></a>
        <Button size="icon" variant="ghost" className="ml-auto" onClick={onRemove} aria-label={`Remove the column from ${use.list}`}><Trash2 /></Button>
      </div>
      {known && !list?.published && (
        <Callout tone="warn" icon={<ListChecks />} title={list ? `${use.list} is not published yet` : `This domain has no code list ${use.list}`}>
          {list ? "Publish it on the Code lists page. Or remove this column." : "Remove this column, or make the list on the Code lists page."}
        </Callout>
      )}
      <div className="grid gap-3 md:grid-cols-4">
        <div>
          <Label>Column with the source code</Label>
          <NativeSelect value={use.from_column} onChange={(e) => onChange({ from_column: e.target.value })} className="mt-1 font-mono" aria-label="Column with the source code">
            <option value="">Choose a column</option>
            {withOwn(columns, use.from_column).map((c) => <option key={c} value={c}>{c}</option>)}
          </NativeSelect>
        </div>
        <div>
          <Label>Codes of which source system</Label>
          <NativeSelect value={use.system} onChange={(e) => onChange({ system: e.target.value })} className="mt-1" aria-label="Codes of which source system">
            <option value="">Choose a source system</option>
            {withOwn(systems, use.system).map((s) => <option key={s} value={s}>{s}</option>)}
          </NativeSelect>
        </div>
        <div>
          <Label>What the new column gets</Label>
          <NativeSelect value={use.gives ?? "value"} onChange={(e) => onChange({ gives: e.target.value as "value" | "meaning" })} className="mt-1" aria-label="What the new column gets">
            <option value="value">The standard value</option>
            <option value="meaning">Its meaning in words</option>
          </NativeSelect>
        </div>
        <div>
          <Label>Name of the new column</Label>
          <Input value={use.column} onChange={(e) => onChange({ column: e.target.value })} className="mt-1 font-mono" aria-label="Name of the new column from the list" />
        </div>
      </div>
    </div>
  );
}
