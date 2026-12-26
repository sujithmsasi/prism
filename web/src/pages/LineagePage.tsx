// Lineage (D193): where every table and column of a domain comes from, and what uses it. Three views of one page: the
// map of the domain, one table, and one column followed from its source to every table that gets it. Core works it out.
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Download, GitBranch, Search } from "lucide-react";
import { api, type LineageColumn, type LineageOverview, type LineageRule, type LineageTable, type RowKind, type ValueKind } from "@/api";
import { LAYER_LABEL, LineageMap } from "@/components/LineageMap";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox, Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { href } from "@/router";

export const VALUE_LABEL: Record<ValueKind, string> = {
  copy: "Same value",
  rename: "Same value, new name",
  cast: "New type",
  transform: "Worked out",
  aggregate: "Total or rank",
  system: "Added by PRISM",
};

export const ROW_LABEL: Record<RowKind, string> = {
  filter: "Keeps or drops rows",
  join_key: "Matches rows of two tables",
  group_by: "Puts rows together",
  order: "Picks a row, such as the latest",
};

const FOUND = 12;
const CHIPS = 4;

export interface Hit {
  table: LineageOverview["tables"][number];
  column?: string;
}

/** Tables, then columns, whose name has the text. `table.column` finds one column. */
export function searchLineage(tables: LineageOverview["tables"], text: string): Hit[] {
  const q = text.trim().toLowerCase();
  if (!q) return [];
  const named = tables.filter((t) => t.name.toLowerCase().includes(q)).map((table) => ({ table }));
  const columns = tables.flatMap((table) =>
    table.columns.filter((c) => c.toLowerCase().includes(q) || `${table.name}.${c}`.toLowerCase() === q).map((column) => ({ table, column })));
  return [...named, ...columns];
}

/** Datalake tables, and their base copies, that no model reads. */
export function unread(map: LineageOverview): Set<string> {
  const models = new Set(map.tables.filter((t) => t.kind === "model").map((t) => t.id));
  const read = new Set(map.links.filter((l) => models.has(l.target)).map((l) => l.source));
  return new Set(map.tables.filter((t) => !models.has(t.id) && !read.has(t.id)).map((t) => t.id));
}

function Finder({ domain, tables }: { domain: string; tables: LineageOverview["tables"] }) {
  const [text, setText] = useState("");
  const hits = useMemo(() => searchLineage(tables, text), [tables, text]);
  return (
    <div className="relative w-full max-w-md">
      <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
      <Input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setText("")} placeholder="Find a table or a column" className="pl-8" aria-label="Find a table or a column" />
      {text.trim() && (
        <div className="absolute z-20 mt-1 max-h-96 w-full overflow-y-auto rounded-lg border bg-popover p-1 shadow-md">
          {hits.slice(0, FOUND).map(({ table: t, column }) => (
            <a key={`${t.id}.${column ?? ""}`} href={href.lineage(domain, t.id, column)} onClick={() => setText("")} className="flex items-center justify-between gap-2 rounded px-2 py-1.5 text-foreground hover:bg-accent hover:no-underline">
              <span className="min-w-0 truncate font-mono text-xs">{t.name}{column && <span className="text-primary">.{column}</span>}</span>
              <Badge tone="outline">{LAYER_LABEL[t.layer]}</Badge>
            </a>
          ))}
          {hits.length === 0 && <div className="px-2 py-1.5 text-sm text-muted-foreground">Nothing has this name.</div>}
          {hits.length > FOUND && <div className="px-2 py-1.5 text-xs text-muted-foreground">{hits.length - FOUND} more. Type more letters to find them.</div>}
        </div>
      )}
    </div>
  );
}

type Names = Map<string, LineageTable>;

function ColumnChip({ domain, names, table, column, showLayer }: { domain: string; names: Names; table: string; column: string; showLayer?: boolean }) {
  const t = names.get(table);
  // One object has the same name in every layer, so the layer tells its tables apart.
  const twins = showLayer && t && [...names.values()].filter((x) => x.name === t.name).length > 1;
  return (
    <a href={href.lineage(domain, table, column)} className="inline-flex max-w-full items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-foreground" title={`${t?.name ?? table}.${column}, ${t ? LAYER_LABEL[t.layer] : ""}`}>
      <Mono className="min-w-0 break-words text-xs"><span className="text-muted-foreground">{t?.name ?? table}.</span>{column}</Mono>
      {twins && <span className="shrink-0 text-[11px] text-muted-foreground">{LAYER_LABEL[t.layer]}</span>}
    </a>
  );
}

function Chips({ domain, names, ends }: { domain: string; names: Names; ends: { table: string; column: string }[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? ends : ends.slice(0, CHIPS);
  return (
    <div className="flex flex-wrap items-center gap-1">
      {shown.map((e) => <ColumnChip key={`${e.table}.${e.column}`} domain={domain} names={names} table={e.table} column={e.column} showLayer />)}
      {ends.length > shown.length && (
        <button type="button" onClick={() => setAll(true)} className="cursor-pointer text-xs text-primary hover:underline">{ends.length - shown.length} more</button>
      )}
    </div>
  );
}

function MadeBy({ column }: { column: LineageColumn }) {
  if (column.unknown) return <div className="text-xs text-warning">{column.unknown}</div>;
  return (
    <>
      {column.made_by.map((m, i) => (
        <div key={i} className="mt-1 text-xs">
          {m.step && <span className="text-muted-foreground">Step {m.step}: </span>}
          <code className="break-words font-mono text-[11px]">{m.sql}</code>
        </div>
      ))}
    </>
  );
}

const strongest = (kinds: ValueKind[]): ValueKind | null => (Object.keys(VALUE_LABEL) as ValueKind[]).filter((k) => kinds.includes(k)).at(-1) ?? null;

function How({ kinds, column }: { kinds: ValueKind[]; column: LineageColumn }) {
  const kind = strongest(kinds);
  const label = kind ? VALUE_LABEL[kind] : column.unknown ? "Not known" : column.made_by.length ? "Worked out, from no column" : column.system ? VALUE_LABEL.system : null;
  return (
    <>
      {label && <div className="whitespace-nowrap text-sm">{label}</div>}
      <MadeBy column={column} />
    </>
  );
}

function Rules({ domain, names, rules, title, note, showTarget }: { domain: string; names: Names; rules: LineageRule[]; title: string; note: string; showTarget?: boolean }) {
  if (!rules.length) return null;
  return (
    <Card className="overflow-x-auto p-0">
      <div className="border-b px-4 py-3">
        <h2 className="text-sm font-semibold">{title}</h2>
        <p className="text-xs text-muted-foreground">{note}</p>
      </div>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            {showTarget && <TableHead>Table</TableHead>}
            <TableHead>Column</TableHead>
            <TableHead>What it does</TableHead>
            <TableHead>SQL</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rules.map((r, i) => (
            <TableRow key={i} className="align-top">
              {showTarget && <TableCell><a href={href.lineage(domain, r.target)} className="font-mono text-xs">{names.get(r.target)?.name ?? r.target.split(/[.@]/)[1]}</a></TableCell>}
              <TableCell><ColumnChip domain={domain} names={names} table={r.table} column={r.column} /></TableCell>
              <TableCell className="text-sm">{ROW_LABEL[r.kind]}</TableCell>
              <TableCell><code className="break-words font-mono text-[11px]">{r.condition}</code></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  );
}

const byId = (tables: LineageTable[]): Names => new Map(tables.map((t) => [t.id, t]));

function WholeMap({ domain, map }: { domain: string; map: LineageOverview }) {
  const [all, setAll] = useState(false);
  const alone = useMemo(() => unread(map), [map]);
  // The page's own columns are only for the search, so the boxes stay small.
  const tables = useMemo(() => map.tables.filter((t) => all || !alone.has(t.id)).map((t) => ({ ...t, columns: undefined })), [map, all, alone]);
  if (!map.tables.length) {
    return <EmptyState title="No published tables yet" icon={<GitBranch />}>Publish an object or a model, and its lineage appears here.</EmptyState>;
  }
  return (
    <>
      {alone.size > 0 && (
        <label className="flex w-fit cursor-pointer items-center gap-2 text-sm">
          <Checkbox checked={all} onChange={(e) => setAll(e.target.checked)} />
          Show {alone.size} table{alone.size === 1 ? "" : "s"} that no model reads
        </label>
      )}
      {tables.length ? (
        <Card className="p-0" data-tour="lineage"><LineageMap tables={tables} lines={map.links} hrefFor={(t, c) => href.lineage(domain, t, c)} /></Card>
      ) : (
        <EmptyState title="No model reads a table yet" icon={<GitBranch />}>Build a model from your datalake tables, and the lines appear here.</EmptyState>
      )}
    </>
  );
}

function TableView({ domain, table }: { domain: string; table: string }) {
  const q = useQuery({ queryKey: ["domain", domain, "lineage", "table", table], queryFn: () => api.lineageTable(domain, table) });
  const [added, setAdded] = useState(false);
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <PageSkeleton />;
  const { table: t, columns, rules, map } = q.data;
  const names = byId(map.tables);
  const shown = columns.filter((c) => added || !c.system);
  const hidden = columns.filter((c) => c.system).length;
  return (
    <>
      <TableTitle domain={domain} table={t} />
      {t.problem && (
        <Callout tone="warn" icon={<AlertTriangle />} title="PRISM cannot follow the SQL of this model">
          {t.problem}. The map still shows the tables it reads.
        </Callout>
      )}
      <Card className="p-0"><LineageMap tables={map.tables} lines={map.links} selected={table} hrefFor={(x, c) => href.lineage(domain, x, c)} /></Card>
      {hidden > 0 && (
        <label className="flex w-fit cursor-pointer items-center gap-2 text-sm">
          <Checkbox checked={added} onChange={(e) => setAdded(e.target.checked)} /> Show columns PRISM adds ({hidden})
        </label>
      )}
      <Card className="overflow-x-auto p-0">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Column</TableHead>
              <TableHead>Where it comes from</TableHead>
              <TableHead>How</TableHead>
              <TableHead>Used by</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {shown.map((c) => (
              <TableRow key={c.name} className="align-top">
                <TableCell className="max-w-72">
                  <a href={href.lineage(domain, table, c.name)} className="break-words font-mono text-[13px] font-medium text-foreground hover:text-primary">{c.name}</a>
                  {c.type && <span className="ml-2 text-xs text-muted-foreground">{c.type}</span>}
                  {c.classification && <Badge tone="warn" className="ml-2">{c.classification}</Badge>}
                  {c.description && <div className="mt-0.5 text-xs text-muted-foreground">{c.description}</div>}
                </TableCell>
                <TableCell className="max-w-80"><Chips domain={domain} names={names} ends={c.from} /></TableCell>
                <TableCell className="max-w-96"><How kinds={c.from.map((f) => f.kind)} column={c} /></TableCell>
                <TableCell className="max-w-80">
                  <Chips domain={domain} names={names} ends={c.used_by.filter((u) => u.kind !== "system" || c.system)} />
                  {c.decides.length > 0 && <div className="mt-1 text-xs text-muted-foreground">Decides rows in {[...new Set(c.decides.map((d) => names.get(d.target)?.name ?? d.target))].join(", ")}</div>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
      <Rules domain={domain} names={names} rules={rules} title="What decides which rows it has" note="These columns are not always in the table, but a change in them changes its rows." />
    </>
  );
}

function TableTitle({ domain, table: t, column }: { domain: string; table: LineageTable; column?: string }) {
  const own = t.kind === "model" ? href.model(domain, t.name) : href.object(domain, t.object ?? t.name);
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button variant="ghost" size="sm" asChild>
        <a href={href.lineage(domain, column ? t.id : null)} className="hover:no-underline"><ArrowLeft /> {column ? t.name : "Whole domain"}</a>
      </Button>
      <h2 className="min-w-0 break-words font-mono text-lg font-semibold">{t.name}{column && <span className="text-primary">.{column}</span>}</h2>
      <Badge tone="outline">{LAYER_LABEL[t.layer]}</Badge>
      {t.status === "draft" && <Badge tone="warn">Draft</Badge>}
      <a href={own} className="text-sm">{t.kind === "model" ? "Open the model" : "Open the object"}</a>
    </div>
  );
}

function ColumnView({ domain, table, column }: { domain: string; table: string; column: string }) {
  const q = useQuery({ queryKey: ["domain", domain, "lineage", "column", table, column], queryFn: () => api.lineageColumn(domain, table, column) });
  const lines = useMemo(
    () => (q.data?.edges ?? []).map((e) => ({ source: e.source.table, target: e.target.table, sourceColumn: e.source.column, targetColumn: e.target.column, kind: e.kind })),
    [q.data],
  );
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <PageSkeleton />;
  const { tables, edges, decides } = q.data;
  const own = tables.find((t) => t.id === table);
  const names = byId(tables);
  return (
    <>
      {own && <TableTitle domain={domain} table={own} column={column} />}
      <Card className="p-0"><LineageMap tables={tables} lines={lines} selected={table} selectedColumn={column} hrefFor={(t, c) => href.lineage(domain, t, c)} /></Card>
      <p className="text-xs text-muted-foreground">A full line passes the value on as it is. A broken line changes it.</p>
      <Card className="overflow-x-auto p-0">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Layer</TableHead>
              <TableHead>Column</TableHead>
              <TableHead>Where it comes from</TableHead>
              <TableHead>How</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {tables.flatMap((t) => t.columns.map((c) => {
              const from = edges.filter((e) => e.target.table === t.id && e.target.column === c.name);
              const chosen = t.id === table && c.name === column;
              return (
                <TableRow key={`${t.id}.${c.name}`} className={chosen ? "bg-info-soft align-top" : "align-top"}>
                  <TableCell><Badge tone="outline">{LAYER_LABEL[t.layer]}</Badge></TableCell>
                  <TableCell className="max-w-72"><ColumnChip domain={domain} names={names} table={t.id} column={c.name} /></TableCell>
                  <TableCell className="max-w-80"><Chips domain={domain} names={names} ends={from.map((e) => e.source)} /></TableCell>
                  <TableCell className="max-w-96">{t.layer === "source" ? <span className="text-xs text-muted-foreground">Sent by {t.system}</span> : <How kinds={from.map((e) => e.kind)} column={c} />}</TableCell>
                </TableRow>
              );
            }))}
          </TableBody>
        </Table>
      </Card>
      <Rules domain={domain} names={names} rules={decides} showTarget title="Tables where it decides which rows they have" note="These tables may not have the column, but a change in it changes their rows." />
    </>
  );
}

export function LineagePage({ domain, table, column }: { domain: string; table: string | null; column: string | null }) {
  const q = useQuery({ queryKey: ["domain", domain, "lineage"], queryFn: () => api.lineage(domain) });
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <PageSkeleton />;
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Run and check"
        title="Lineage"
        description="Where every table and column in this domain comes from, and what uses it. PRISM reads this from the published specs and the SQL of the models."
        actions={(["csv", "json"] as const).map((format) => (
          <Button key={format} variant="outline" asChild>
            <a href={api.lineageExportUrl(domain, format)} download className="hover:no-underline"><Download /> Export {format.toUpperCase()}</a>
          </Button>
        ))}
      />
      <Finder domain={domain} tables={q.data.tables} />
      {table && column ? <ColumnView key={`${table}.${column}`} domain={domain} table={table} column={column} />
        : table ? <TableView key={table} domain={domain} table={table} />
        : <WholeMap domain={domain} map={q.data} />}
    </div>
  );
}
