import { useEffect, useMemo, useState } from "react";
import {
  flexRender,
  getCoreRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ArrowUpDown, Boxes, FolderTree, KeyRound, MapPin, PencilLine, Plus, Search, Trash2, User, X } from "lucide-react";
import { api, type Health, type ObjectSummary, type SystemMethodView } from "@/api";
import {
  ConnectorIcon,
  HEALTH,
  HealthDot,
  RUNNABLE_CONNECTORS,
  SystemIcon,
  methodKey,
  methodKeyLabel,
  methodLabel,
  methodsLabel,
} from "@/components/health";
import { EmptyState, ErrorState, Meta, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { DeleteSystem } from "@/components/DeleteSystem";
import { RenameSystem } from "@/components/RenameSystem";
import { RunStatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox, Input, NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { formatTime, humanize } from "@/format";
import { cn } from "@/lib/utils";
import { queryClient, useRunGroups, useSourceSystem } from "@/queries";
import { href } from "@/router";
import { DatabaseTab } from "./DatabaseSource";
import { RestConnectionCard } from "./RestApiSource";
import { SalesforceTab } from "./SalesforceSource";
import { NeedsAttention } from "./DomainHome";

const TABS = ["objects", "runs", "drafts", "database", "salesforce", "rest"] as const;
const PAGE_SIZE = 25;

export interface ObjectFilters {
  q: string;
  status: Health | "";
  mode: string;
  group: string;
  method?: string; // file_csv, jdbc, cdc_qlik, cdc_aws_dms... (D104)
}

export function filtersFrom(query: URLSearchParams): ObjectFilters {
  return {
    q: query.get("q") ?? "",
    status: (query.get("status") as Health | null) ?? "",
    mode: query.get("mode") ?? "",
    group: query.get("group") ?? "",
    method: query.get("method") ?? "",
  };
}

/** Client-side filtering is enough for hundreds of rows; the filters live in the URL so views can be shared. */
export function filterObjects(objects: ObjectSummary[], f: ObjectFilters): ObjectSummary[] {
  const needle = f.q.trim().toLowerCase();
  return objects.filter((o) => {
    if (f.status && (o.health ?? "never_run") !== f.status) return false;
    if (f.mode && o.load_mode !== f.mode) return false;
    if (f.group && (o.group ?? "") !== f.group) return false;
    if (f.method && objectMethod(o) !== f.method) return false;
    if (needle) {
      const hay = [o.object, o.description ?? "", o.group ?? "", ...(o.tags ?? []), o.source?.source_table ?? ""].join(" ").toLowerCase();
      if (!hay.includes(needle)) return false;
    }
    return true;
  });
}

/** The object's method key; summaries without one (older API) fall back to the connector. */
export const objectMethod = (o: ObjectSummary) => o.method ?? methodKey({ connector: o.connector });

function TestsCell({ t }: { t: ObjectSummary["tests"] }) {
  if (t.total === 0) return <span className="text-muted-foreground">—</span>;
  return (
    <span className={cn("tabular-nums text-xs font-medium", t.failed ? "text-danger" : "text-success")}>
      {t.passed}/{t.total}
    </span>
  );
}

function columnsFor(connectors: string[], domain: string): ColumnDef<ObjectSummary>[] {
  const cols: ColumnDef<ObjectSummary>[] = [
    {
      id: "object",
      header: "Object",
      accessorFn: (o) => o.object,
      cell: ({ row }) => (
        <div className="min-w-44 max-w-64">
          <a href={href.object(domain, row.original.object)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
            {row.original.object}
          </a>
          <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">{row.original.description}</div>
        </div>
      ),
    },
  ];
  {
    cols.push({
      id: "method",
      header: "Method",
      accessorFn: (o) => methodKeyLabel(objectMethod(o)),
      cell: ({ row }) => (
        <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs">
          <ConnectorIcon connector={row.original.connector} className="size-3.5 text-muted-foreground" />
          {methodKeyLabel(objectMethod(row.original))}
        </span>
      ),
    });
  }
  if (connectors.includes("jdbc")) {
    cols.push({
      id: "source_table",
      header: "Source table",
      accessorFn: (o) => (o.connector === "jdbc" ? `${o.source?.source_schema ?? ""}.${o.source?.source_table ?? ""}` : ""),
      cell: (info) => <Mono className="text-xs text-muted-foreground">{(info.getValue() as string) || "—"}</Mono>,
    });
  }
  cols.push(
    { id: "group", header: "Group", accessorFn: (o) => o.group ?? "", cell: (i) => (i.getValue() as string) || <span className="text-muted-foreground">—</span> },
    {
      id: "load_mode",
      header: "Load",
      accessorFn: (o) => (o.connector === "jdbc" ? (o.source?.extract ?? o.load_mode) : o.load_mode),
      cell: (i) => <Badge tone="outline">{humanize(i.getValue() as string)}</Badge>,
    },
    {
      id: "health",
      header: "Status",
      accessorFn: (o) => ["failed", "schema_change", "draft", "healthy", "never_run"].indexOf(o.health ?? "never_run"),
      cell: ({ row }) => (
        <span className="inline-flex items-center gap-2 whitespace-nowrap text-xs">
          <HealthDot health={row.original.health} />
          {HEALTH[row.original.health ?? "never_run"].label}
        </span>
      ),
    },
    {
      id: "last_run",
      header: "Last run",
      accessorFn: (o) => o.last_run?.started ?? "",
      cell: ({ row }) =>
        row.original.runnable === false ? (
          <span className="text-xs text-muted-foreground" title="Run is not available yet for this method">—</span>
        ) : (
          <div>
            <RunStatusBadge status={row.original.last_run?.status} />
            {row.original.last_run && <div className="mt-1 text-xs text-muted-foreground">{formatTime(row.original.last_run.finished)}</div>}
          </div>
        ),
    },
    { id: "rows", header: "Rows", accessorFn: (o) => o.datalake_rows ?? 0, cell: (i) => <span className="tabular-nums">{(i.getValue() as number).toLocaleString()}</span> },
    { id: "tests", header: "Tests", accessorFn: (o) => o.tests.passed, cell: ({ row }) => <TestsCell t={row.original.tests} /> },
    {
      id: "alerts",
      header: "Changes",
      accessorFn: (o) => o.open_alerts,
      cell: (i) => ((i.getValue() as number) ? <Badge tone="warn">{i.getValue() as number}</Badge> : <span className="text-muted-foreground">—</span>),
    },
    { id: "version", header: "Version", accessorFn: (o) => o.spec_version, cell: (i) => <span className="tabular-nums">v{i.getValue() as number}</span> },
    {
      id: "draft",
      header: "Draft",
      accessorFn: (o) => (o.open_draft ? 1 : 0),
      cell: ({ row }) =>
        row.original.open_draft ? (
          <a href={href.edit(domain, row.original.object)}>
            <Badge tone="info">Open</Badge>
          </a>
        ) : (
          <span className="text-muted-foreground">—</span>
        ),
    },
  );
  return cols;
}

export interface Selection {
  selected: string[];
  onChange: (selected: string[]) => void;
}

export function ObjectsGrid({
  domain,
  connectors,
  objects,
  selection,
}: {
  domain: string;
  /** The methods of the objects in this table; jdbc adds the Source table column (D104). */
  connectors: string[];
  objects: ObjectSummary[];
  selection?: Selection;
}) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const columns = useMemo(() => {
    const cols = columnsFor(connectors, domain);
    if (!selection) return cols;
    const { selected, onChange } = selection;
    const names = objects.map((o) => o.object);
    const all = names.length > 0 && names.every((n) => selected.includes(n));
    const select: ColumnDef<ObjectSummary> = {
      id: "select",
      enableSorting: false,
      header: () => (
        <Checkbox
          aria-label="Select every object shown"
          checked={all}
          onChange={() => onChange(all ? selected.filter((n) => !names.includes(n)) : [...new Set([...selected, ...names])])}
        />
      ),
      cell: ({ row }) => (
        <Checkbox
          aria-label={`Select ${row.original.object}`}
          checked={selected.includes(row.original.object)}
          onChange={(e) =>
            onChange(e.target.checked ? [...selected, row.original.object] : selected.filter((n) => n !== row.original.object))
          }
        />
      ),
    };
    return [select, ...cols];
  }, [connectors, domain, selection, objects]);
  const table = useReactTable({
    data: objects,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    initialState: { pagination: { pageSize: PAGE_SIZE } },
  });
  const { pageIndex } = table.getState().pagination;
  return (
    <>
      <Table>
        <TableHeader>
          {table.getHeaderGroups().map((g) => (
            <TableRow key={g.id} className="hover:bg-transparent">
              {g.headers.map((h) => {
                const dir = h.column.getIsSorted();
                const Icon = dir === "asc" ? ArrowUp : dir === "desc" ? ArrowDown : ArrowUpDown;
                if (!h.column.getCanSort()) {
                  return (
                    <TableHead key={h.id} className="w-10">
                      {flexRender(h.column.columnDef.header, h.getContext())}
                    </TableHead>
                  );
                }
                return (
                  <TableHead key={h.id}>
                    <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={h.column.getToggleSortingHandler()}>
                      {flexRender(h.column.columnDef.header, h.getContext())}
                      <Icon className={cn("size-3", dir ? "text-foreground" : "opacity-40")} />
                    </button>
                  </TableHead>
                );
              })}
            </TableRow>
          ))}
        </TableHeader>
        <TableBody>
          {table.getRowModel().rows.map((r) => (
            <TableRow key={r.id}>
              {r.getVisibleCells().map((c) => (
                <TableCell key={c.id}>{flexRender(c.column.columnDef.cell, c.getContext())}</TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {objects.length > PAGE_SIZE && (
        <div className="flex items-center justify-between border-t px-5 py-2.5 text-xs text-muted-foreground">
          <span>
            {pageIndex * PAGE_SIZE + 1}–{Math.min((pageIndex + 1) * PAGE_SIZE, objects.length)} of {objects.length}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => table.previousPage()} disabled={!table.getCanPreviousPage()}>
              Previous
            </Button>
            <Button variant="outline" size="sm" onClick={() => table.nextPage()} disabled={!table.getCanNextPage()}>
              Next
            </Button>
          </div>
        </div>
      )}
    </>
  );
}

/** Add-method choices, as onboarding names them (D53): CDC is one method per system, with its tool. */
export const METHOD_CHOICES: { id: string; connector: string; cdc_tool?: "qlik" | "aws_dms"; label: string }[] = [
  { id: "file", connector: "file_csv", label: "CSV files" },
  { id: "json", connector: "file_json", label: "JSON files" },
  { id: "jdbc", connector: "jdbc", label: "JDBC" },
  { id: "cdc_qlik", connector: "cdc", cdc_tool: "qlik", label: "CDC (Qlik)" },
  { id: "cdc_aws_dms", connector: "cdc", cdc_tool: "aws_dms", label: "CDC (AWS DMS)" },
  { id: "kafka", connector: "kafka", label: "Kafka" },
  { id: "salesforce", connector: "salesforce", label: "Salesforce" },
  { id: "rest_api", connector: "rest_api", label: "REST API" },
];

/** The ways this system delivers data (D104): each method's settings and how many objects use it. */
export function MethodsStrip({ domain, system, methods }: { domain: string; system: string; methods: SystemMethodView[] }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const have = new Set(methods.filter((m) => m.configured).map((m) => m.connector));
  const choices = METHOD_CHOICES.filter((c) => !have.has(c.connector));
  const add = async (id: string) => {
    const c = METHOD_CHOICES.find((x) => x.id === id);
    if (!c) return;
    setBusy(true);
    setError(null);
    try {
      await api.addSystemMethod(domain, system, { connector: c.connector, cdc_tool: c.cdc_tool ?? null });
      await queryClient.invalidateQueries();
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 border-b px-5 py-3">
        <span className="text-sm font-semibold">Ingestion methods</span>
        <span className="text-xs text-muted-foreground">How {system} delivers data. Each object uses one method; settings are per method.</span>
        {choices.length > 0 && (
          <NativeSelect aria-label="Add method" className="ml-auto w-48" value="" disabled={busy} onChange={(e) => e.target.value && add(e.target.value)}>
            <option value="">{busy ? "Adding…" : "Add method…"}</option>
            {choices.map((c) => (
              <option key={c.id} value={c.id}>{c.label}</option>
            ))}
          </NativeSelect>
        )}
      </div>
      {error && <p className="px-5 pt-3 text-sm text-danger">{error}</p>}
      <ul className="grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-3 3xl:grid-cols-4" aria-label="Methods">
        {methods.map((m) => (
          <li key={m.method} className={cn("rounded-lg border px-3 py-2.5", !m.configured && "border-warning/50 bg-warning-soft")}>
            <div className="flex items-center gap-2">
              <ConnectorIcon connector={m.connector} className="text-primary" />
              <span className="text-sm font-medium">{methodLabel(m)}</span>
              <Badge tone="muted" className="ml-auto">
                {m.object_count} {m.object_count === 1 ? "object" : "objects"}
              </Badge>
            </div>
            <div className="mt-1.5 space-y-0.5 text-xs text-muted-foreground">
              {m.landing_location && (
                <div className="flex items-center gap-1.5 [&_svg]:size-3.5 [&_svg]:shrink-0">
                  <MapPin /> Landing <Mono className="text-xs text-foreground">{m.landing_location}</Mono>
                </div>
              )}
              {m.connection_ref && (
                <div className="flex items-center gap-1.5 [&_svg]:size-3.5 [&_svg]:shrink-0">
                  <KeyRound /> Connection <Mono className="text-xs text-foreground">{m.connection_ref}</Mono>
                </div>
              )}
              {!m.configured && <div>Objects use this method, but the system does not list it. Add it to give it settings.</div>}
              {m.configured && m.connector === "salesforce" && (
                <div>Bulk API and REST API objects pull their records from the org on Run now; Pub/Sub API objects listen to their change event channel for a few minutes; AppFlow objects run on simulated AppFlow output.</div>
              )}
              {m.configured && m.connector !== "salesforce" && !RUNNABLE_CONNECTORS.includes(m.connector) && (
                <div>Specified and published here; Run now is not available yet.</div>
              )}
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function SourceSystemPage({ domain, system, tab, query }: { domain: string; system: string; tab: string; query: URLSearchParams }) {
  const { data, error, isLoading } = useSourceSystem(domain, system);
  const [filters, setFilters] = useState<ObjectFilters>(() => filtersFrom(query));
  const [renaming, setRenaming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const runGroups = useRunGroups(domain);
  const isDb = !!data?.system.methods.some((m) => m.connector === "jdbc" && m.configured);
  const isSf = !!data?.system.methods.some((m) => m.connector === "salesforce" && m.configured);
  const isRest = !!data?.system.methods.some((m) => m.connector === "rest_api" && m.configured);
  const offered = { database: isDb, salesforce: isSf, rest: isRest }[tab] ?? true;
  const active = (TABS as readonly string[]).includes(tab) && (offered || !data) ? tab : "objects";

  // Keep the filters in the URL (replace, so typing does not fill the history).
  useEffect(() => {
    const params: Record<string, string> = {
      q: filters.q,
      status: filters.status,
      mode: filters.mode,
      group: filters.group,
      method: filters.method ?? "",
    };
    const next = href.system(domain, system, active, params);
    if (window.location.hash !== next) window.history.replaceState(null, "", next);
  }, [filters, domain, system, active]);

  const visible = useMemo(() => filterObjects(data?.objects ?? [], filters), [data, filters]);
  if (error) return <ErrorState error={error} />;
  if (isLoading || !data) return <PageSkeleton />;
  const s = data.system;
  const groups = s.groups;
  const modes = [...new Set(data.objects.map((o) => o.load_mode))].sort();
  const filtered = filters.q || filters.status || filters.mode || filters.group || filters.method;
  const methods = s.methods;
  const connectors = [...new Set(data.objects.map((o) => o.connector))];
  const onlyJdbc = methods.length === 1 && methods[0].connector === "jdbc";
  const set = (patch: Partial<ObjectFilters>) => setFilters((f) => ({ ...f, ...patch }));

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Source system · {methodsLabel(methods)}</>}
        title={
          <>
            <SystemIcon methods={methods} className="size-6 text-primary" />
            <Mono className="text-2xl">{s.name}</Mono>
            <Badge tone={HEALTH[s.health].tone}>
              <HealthDot health={s.health} /> {HEALTH[s.health].label}
            </Badge>
          </>
        }
        description={s.description}
        meta={
          <>
            <Meta icon={<Boxes />} label="Objects">{s.object_count}</Meta>
            <Meta label={methods.length === 1 ? "Method" : "Methods"}>{methods.length}</Meta>
            <Meta icon={<User />} label="Owner">{s.owner ?? data.domain_owner}</Meta>
            {groups.length > 0 && <Meta icon={<FolderTree />} label="Groups">{groups.length}</Meta>}
          </>
        }
        actions={
          <div className="flex gap-2">
            <Button asChild>
              <a href={href.onboard(domain, null, s.name)} className="hover:no-underline">
                <Plus /> New object
              </a>
            </Button>
            <Button variant="outline" onClick={() => { setDeleting(false); setRenaming(true); }}>
              <PencilLine /> Rename system
            </Button>
            <Button variant="outline" onClick={() => { setRenaming(false); setDeleting(true); }}>
              <Trash2 /> Delete system
            </Button>
          </div>
        }
      />
      {renaming && (
        <RenameSystem
          domain={domain}
          system={s.name}
          check={data.rename}
          onCancel={() => setRenaming(false)}
          onRenamed={(name) => {
            setRenaming(false);
            window.location.hash = href.system(domain, name);
          }}
        />
      )}

      {deleting && (
        <DeleteSystem
          domain={domain}
          system={s.name}
          check={data.delete}
          onCancel={() => setDeleting(false)}
          onDeleted={() => {
            setDeleting(false);
            window.location.hash = href.domain(domain);
          }}
        />
      )}

      <MethodsStrip domain={domain} system={s.name} methods={methods} />

      <Tabs value={active} onValueChange={(t) => window.location.replace(href.system(domain, system, t))}>
        <TabsList>
          <TabsTrigger value="objects">Objects <Badge tone="muted">{data.objects.length}</Badge></TabsTrigger>
          <TabsTrigger value="runs">Runs <Badge tone="muted">{data.runs.length}</Badge></TabsTrigger>
          <TabsTrigger value="drafts">Drafts <Badge tone={data.drafts.length ? "warn" : "muted"}>{data.drafts.length}</Badge></TabsTrigger>
          {isDb && <TabsTrigger value="database">Connection and tables</TabsTrigger>}
          {isSf && <TabsTrigger value="salesforce">Connection and objects</TabsTrigger>}
          {isRest && <TabsTrigger value="rest">REST API connection</TabsTrigger>}
        </TabsList>

        <TabsContent value="objects" className="pt-4">
          <Card>
            <div className="flex flex-wrap items-center gap-2 border-b px-5 py-3">
              <div className="relative w-full max-w-xs">
                <Search className="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
                <Input className="pl-8" value={filters.q} onChange={(e) => set({ q: e.target.value })} placeholder="Filter objects" aria-label="Filter objects" />
              </div>
              <NativeSelect className="w-44" value={filters.status} onChange={(e) => set({ status: e.target.value as Health | "" })} aria-label="Status">
                <option value="">Any status</option>
                {(Object.keys(HEALTH) as Health[]).map((h) => (
                  <option key={h} value={h}>{HEALTH[h].label}</option>
                ))}
              </NativeSelect>
              <NativeSelect className="w-40" value={filters.mode} onChange={(e) => set({ mode: e.target.value })} aria-label="Load mode">
                <option value="">Any load mode</option>
                {modes.map((m) => (
                  <option key={m} value={m}>{humanize(m)}</option>
                ))}
              </NativeSelect>
              {methods.length > 1 && (
                <NativeSelect className="w-44" value={filters.method ?? ""} onChange={(e) => set({ method: e.target.value })} aria-label="Method">
                  <option value="">Any method</option>
                  {methods.map((m) => (
                    <option key={m.method} value={m.method}>{methodLabel(m)}</option>
                  ))}
                </NativeSelect>
              )}
              {groups.length > 0 && (
                <NativeSelect className="w-40" value={filters.group} onChange={(e) => set({ group: e.target.value })} aria-label={onlyJdbc ? "Source schema" : "Group"}>
                  <option value="">{onlyJdbc ? "Any schema" : "Any group"}</option>
                  {groups.map((g) => (
                    <option key={g} value={g}>{g}</option>
                  ))}
                </NativeSelect>
              )}
              {filtered && (
                <Button variant="ghost" size="sm" onClick={() => setFilters({ q: "", status: "", mode: "", group: "", method: "" })}>
                  <X /> Clear
                </Button>
              )}
              <span className="ml-auto text-xs text-muted-foreground">
                {visible.length} of {data.objects.length} objects
              </span>
            </div>
            {visible.length === 0 ? (
              <div className="p-5">
                <EmptyState title={data.objects.length ? "No objects match these filters" : "No objects yet"}>
                  {data.objects.length
                    ? "Clear the filters to see every object."
                    : isDb
                      ? "Open Connection and tables to import tables from the database, or use New object."
                      : isSf
                        ? "Open Connection and objects to import objects from the Salesforce org, or use New object."
                        : isRest
                          ? "Set up the REST API connection, then use New object."
                      : "Use New object to onboard the first object of this system."}
                </EmptyState>
              </div>
            ) : (
              <>
                {selected.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 border-b bg-info-soft px-5 py-2 text-sm" role="region" aria-label="Selected objects">
                    <span className="font-medium">{selected.length} selected</span>
                    <span className="text-muted-foreground">Club them into one execution:</span>
                    <NativeSelect
                      aria-label="Add to run group"
                      className="w-64 bg-card"
                      value=""
                      onChange={(e) => e.target.value && (window.location.hash = href.editRunGroup(domain, e.target.value, selected))}
                    >
                      <option value="">Add to run group…</option>
                      <option value="new">New run group</option>
                      {(runGroups.data ?? []).map((g) => (
                        <option key={g.name} value={g.name}>
                          {g.name} ({g.members.length} members)
                        </option>
                      ))}
                    </NativeSelect>
                    <Button variant="ghost" size="sm" onClick={() => setSelected([])}>
                      <X /> Clear selection
                    </Button>
                  </div>
                )}
                <ObjectsGrid domain={domain} connectors={connectors} objects={visible} selection={{ selected, onChange: setSelected }} />
              </>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="runs" className="pt-4">
          <Card>
            {data.runs.length === 0 ? (
              <div className="p-5">
                <EmptyState title="No runs yet">Runs of this system's objects appear here.</EmptyState>
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Object</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>File</TableHead>
                    <TableHead>Finished</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.runs.map((r) => (
                    <TableRow key={`${r.object}-${r.batch_id}-${r.started}`}>
                      <TableCell>
                        <a href={href.object(domain, r.object, "runs")} className="font-mono text-[13px]">{r.object}</a>
                      </TableCell>
                      <TableCell><RunStatusBadge status={r.status} /></TableCell>
                      <TableCell className="font-mono text-xs text-muted-foreground">{r.file}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{formatTime(r.finished)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="drafts" className="pt-4">
          <Card>
            <NeedsAttention domain={domain} items={data.drafts} limit={100} />
          </Card>
        </TabsContent>

        {isDb && (
          <TabsContent value="database" className="pt-4">
            <DatabaseTab domain={domain} system={system} />
          </TabsContent>
        )}
        {isSf && (
          <TabsContent value="salesforce" className="pt-4">
            <SalesforceTab domain={domain} system={system} />
          </TabsContent>
        )}
        {isRest && (
          <TabsContent value="rest" className="pt-4">
            <RestConnectionCard domain={domain} system={system} />
          </TabsContent>
        )}
      </Tabs>
    </div>
  );
}
