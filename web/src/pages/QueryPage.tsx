// Query panel (D102): read-only SQL over a domain's local test data, with DuckDB. The table browser lists the
// staging, datalake and base tables of the domain's objects and its model tables; the editor runs one SELECT at a
// time with a row limit; queries can be saved per object, model or for the whole domain. Core refuses anything but
// a single SELECT, so the page never needs to check that itself.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import {
  ChevronRight,
  Clock,
  Database,
  Download,
  FolderOpen,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Save,
  Search,
  ShieldCheck,
  Sparkles,
  SquareTerminal,
  Table2,
  Trash2,
  WandSparkles,
} from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, queryApi, type QueryResult, type QueryScopeKind, type QueryTable, type SavedQuery } from "@/api";
import { setQueryEditorSql } from "@/assistant/context";
import { DataTable } from "@/components/DataTable";
import { Callout, EmptyState, ErrorState, Mono, PageHeader } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { formatTime } from "@/format";
import { usePersisted } from "@/lib/persist";
import { cn } from "@/lib/utils";
import { useEngines, useStandardNames } from "@/queries";
import { href, type QueryParams } from "@/router";

const LAYER_ORDER = ["staging", "datalake", "base", "master", "mart"];

const NAME_END = 8; // letters of a table name that are never cut: "_changes"

export interface Scope {
  kind: QueryScopeKind;
  ref: string;
}

/** The scope new saved queries go to: the object or model the page was opened for, else the domain. */
export function scopeFor(domain: string, params: QueryParams): Scope {
  if (params.model) return { kind: "model", ref: params.model };
  if (params.object) return { kind: "object", ref: params.object };
  return { kind: "domain", ref: domain };
}

export function scopeLabel(scope: Scope): string {
  return scope.kind === "domain" ? "Whole domain" : `${scope.kind === "model" ? "Model" : "Object"} ${scope.ref}`;
}

/** Results as CSV (the rows shown), for a quick look in a spreadsheet. */
export function toCsv(columns: string[], rows: Record<string, unknown>[]): string {
  const cell = (v: unknown) => {
    if (v === null || v === undefined) return "";
    const s = typeof v === "object" ? JSON.stringify(v) : String(v);
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map(cell).join(","), ...rows.map((r) => columns.map((c) => cell(r[c])).join(","))].join("\n");
}

export function QueryPage({ domain, params }: { domain: string; params: QueryParams }) {
  const qc = useQueryClient();
  const engines = useEngines();
  const sparkReady = (engines.data ?? []).some((e) => e.value === "spark" && e.available);
  const [engine, setEngine] = useState("local");
  const tables = useQuery({ queryKey: ["query", domain, "tables", engine], queryFn: () => queryApi.tables(domain, engine) });
  const saved = useQuery({ queryKey: ["query", domain, "saved"], queryFn: () => queryApi.saved(domain) });

  const [sql, setSql] = useState(params.sql ?? "");
  const [limit, setLimit] = useState(200);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadedSaved, setLoadedSaved] = useState<SavedQuery | null>(null);
  const [scope, setScope] = useState<Scope>(() => scopeFor(domain, params));
  const [browserOpen, setBrowserOpen] = usePersisted<boolean>("prism.query.browserOpen", true);
  const editor = useRef<HTMLTextAreaElement>(null);
  const autoRun = useRef(false);

  useEffect(() => {
    setQueryEditorSql(sql);
  }, [sql]);
  useEffect(() => () => setQueryEditorSql(null), []);

  // What the page opens with: SQL from the link, a saved query, or a starter for an object, run or model.
  useEffect(() => {
    if (params.sql || params.saved) return;
    if (!params.object && !params.model) return;
    let live = true;
    queryApi
      .starter(domain, { object: params.object, model: params.model, batch_id: params.batch, layer: params.layer })
      .then((s) => {
        if (!live) return;
        setSql(s.sql);
        autoRun.current = true;
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [domain, params.object, params.model, params.batch, params.layer, params.sql, params.saved]);

  useEffect(() => {
    if (!params.saved || !saved.data || loadedSaved) return;
    const hit = saved.data.find((q) => q.id === params.saved);
    if (hit) openSaved(hit);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params.saved, saved.data]);

  const run = async (text = sql) => {
    if (!text.trim() || running) return;
    setRunning(true);
    setError(null);
    try {
      setResult(await queryApi.run(domain, text, limit, engine));
    } catch (e) {
      setResult(null);
      setError((e as Error).message.replace(/^\d{3}: /, ""));
    } finally {
      setRunning(false);
    }
  };

  useEffect(() => {
    if (autoRun.current && sql) {
      autoRun.current = false;
      void run(sql);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sql]);

  const openSaved = (q: SavedQuery) => {
    setLoadedSaved(q);
    setScope(q.scope);
    setSql(q.sql);
    autoRun.current = true;
  };

  const insert = (text: string) => {
    const el = editor.current;
    if (!el) return setSql((s) => s + text);
    const start = el.selectionStart ?? sql.length;
    const end = el.selectionEnd ?? sql.length;
    const next = sql.slice(0, start) + text + sql.slice(end);
    setSql(next);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + text.length, start + text.length);
    });
  };

  const onKey = (e: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      void run();
    }
  };

  const format = async () => {
    try {
      setSql((await api.formatSql(sql)).sql);
    } catch {
      /* leave the SQL as typed */
    }
  };

  const limits = tables.data?.limits ?? [50, 200, 1000, 5000];
  // A size container: the table list sits beside the editor only when the page has the room, which is less than
  // the window when Ask PRISM is open (D133). No fixed-position dialog lives inside it.
  return (
    <div className="@container/query space-y-5">
      <PageHeader
        eyebrow="Query data"
        title="Query local test data"
        description="Read-only SQL in DuckDB over the tables your local runs wrote: staging, datalake and base tables of this domain's objects, and model tables. Only SELECT queries run."
        meta={
          <span className="inline-flex items-center gap-1.5">
            <ShieldCheck className="size-3.5 text-success" /> Read-only · synthetic test data · {tables.data?.timeout_s ?? 30}s time limit
          </span>
        }
        actions={
          sparkReady ? (
            <div className="inline-flex rounded-lg border bg-muted/40 p-0.5" role="group" aria-label="Engine tables">
              {["local", "spark"].map((e) => (
                <button
                  key={e}
                  onClick={() => {
                    setEngine(e);
                    setResult(null);
                  }}
                  className={cn(
                    "cursor-pointer rounded-md px-3 py-1 text-sm font-medium transition-colors",
                    engine === e ? "bg-card text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {e === "local" ? "Local tables" : "Spark tables"}
                </button>
              ))}
            </div>
          ) : undefined
        }
      />
      <div className={cn("grid gap-5", browserOpen ? "@3xl/query:grid-cols-[300px_minmax(0,1fr)] @[90rem]/query:grid-cols-[360px_minmax(0,1fr)]" : "grid-cols-1")}>
        {browserOpen ? (
        <TableBrowser
          tables={tables.data?.tables ?? []}
          loading={tables.isLoading}
          error={tables.error}
          domain={domain}
          initialLayer={params.layer}
          onHide={() => setBrowserOpen(false)}
          onInsert={insert}
          onPreview={(t) => {
            const text = `SELECT *\nFROM ${t.name}\nLIMIT 100`;
            setSql(text);
            setLoadedSaved(null);
            setScope(t.kind === "model" ? { kind: "model", ref: t.ref } : { kind: "object", ref: t.ref });
            void run(text);
          }}
        />
        ) : null}
        <div className="min-w-0 space-y-5">
          <Card>
            <CardHeader className="items-center py-2.5">
              <div className="flex min-w-0 items-center gap-2">
                {!browserOpen && (
                  <Button variant="outline" size="sm" onClick={() => setBrowserOpen(true)} aria-label="Show the table list" title="Show the table list">
                    <PanelLeftOpen /> Tables
                  </Button>
                )}
                <SquareTerminal className="size-4 text-muted-foreground" />
                <CardTitle className="truncate">{loadedSaved ? loadedSaved.name : "SQL"}</CardTitle>
                {loadedSaved && (loadedSaved.sql === sql ? <Badge tone="info">saved</Badge> : <Badge tone="warn">edited</Badge>)}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <NativeSelect
                  aria-label="Row limit"
                  value={limit}
                  onChange={(e) => setLimit(Number(e.target.value))}
                  className="w-32"
                >
                  {limits.map((l) => (
                    <option key={l} value={l}>
                      Limit {l.toLocaleString()}
                    </option>
                  ))}
                </NativeSelect>
                <Button variant="outline" size="sm" onClick={format} disabled={!sql.trim()} title="Format the SQL">
                  <WandSparkles /> Format
                </Button>
                <Button size="sm" onClick={() => run()} disabled={!sql.trim() || running} title="Run (Ctrl+Enter)">
                  {running ? <Loader2 className="animate-spin" /> : <Play />} Run
                </Button>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              <Textarea
                ref={editor}
                aria-label="SQL"
                value={sql}
                onChange={(e) => setSql(e.target.value)}
                onKeyDown={onKey}
                spellCheck={false}
                placeholder={"SELECT *\nFROM datalake.<table>\nWHERE <condition>\n\nPick a table on the left, or ask PRISM (Ctrl+I) to write the query for a requirement."}
                className="min-h-44 resize-y rounded-none border-0 bg-transparent px-5 py-3 font-mono text-[13px] leading-relaxed shadow-none focus-visible:ring-0"
              />
              <div className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-2 text-xs text-muted-foreground">
                <span>
                  Name tables <Mono className="text-xs">layer.table</Mono>, such as <Mono className="text-xs">datalake.x</Mono> or{" "}
                  <Mono className="text-xs">base.model</Mono>. Ctrl+Enter runs.
                </span>
                <span className="inline-flex items-center gap-1">
                  <Sparkles className="size-3" /> Ask PRISM can write and check queries
                </span>
              </div>
            </CardContent>
          </Card>
          <SavedQueries
            domain={domain}
            sql={sql}
            scope={scope}
            onScope={setScope}
            params={params}
            saved={saved.data ?? []}
            loaded={loadedSaved}
            onOpen={openSaved}
            onSaved={(q) => {
              setLoadedSaved(q);
              void qc.invalidateQueries({ queryKey: ["query", domain, "saved"] });
            }}
            onDeleted={(id) => {
              if (loadedSaved?.id === id) setLoadedSaved(null);
              void qc.invalidateQueries({ queryKey: ["query", domain, "saved"] });
            }}
          />
          <Results result={result} error={error} running={running} />
        </div>
      </div>
    </div>
  );
}

export interface BrowserLayer {
  layer: string;
  tables: QueryTable[];
  total: number;
  written: number;
}

/** Tables grouped by layer (the browser's databases), in layer order, with data first in each, filtered (D126). */
export function browserLayers(tables: QueryTable[], filter: string, database: string, hideEmpty: boolean): BrowserLayer[] {
  const f = filter.trim().toLowerCase();
  const order = (l: string) => (LAYER_ORDER.indexOf(l) + 99) % 99;
  const layers = [...new Set(tables.map((t) => t.layer))].sort((a, b) => order(a) - order(b));
  return layers
    .filter((l) => database === "all" || l === database)
    .map((l) => {
      const all = tables.filter((t) => t.layer === l);
      const shown = all
        .filter((t) => !hideEmpty || t.exists)
        .filter((t) => !f || t.name.includes(f) || t.ref.includes(f) || t.columns.some((c) => c.name.includes(f)))
        .sort((a, b) => Number(b.exists) - Number(a.exists) || a.table.localeCompare(b.table));
      return { layer: l, tables: shown, total: all.length, written: all.filter((t) => t.exists).length };
    });
}

function TableBrowser({
  tables,
  loading,
  error,
  domain,
  initialLayer,
  onInsert,
  onPreview,
  onHide,
}: {
  tables: QueryTable[];
  loading: boolean;
  error: unknown;
  domain: string;
  initialLayer?: string | null;
  onInsert: (text: string) => void;
  onPreview: (t: QueryTable) => void;
  onHide: () => void;
}) {
  const standard = useStandardNames();
  const [filter, setFilter] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [database, setDatabase] = usePersisted<string>(`prism.query.${domain}.database`, "all");
  const [hideEmptyPref, setHideEmpty] = usePersisted<boolean>("prism.query.hideEmpty", true);
  // Layers start collapsed except the datalake (or the layer the page was opened for); the choice is kept.
  const [expanded, setExpanded] = usePersisted<Record<string, boolean>>(`prism.query.${domain}.expanded`, {});
  const written = tables.filter((t) => t.exists).length;
  // With nothing written yet, hiding empty tables would leave an empty list: show them all with the hint instead.
  const hideEmpty = hideEmptyPref && written > 0;
  const layerNames = useMemo(() => [...new Set(tables.map((t) => t.layer))], [tables]);
  // A link that names a layer (Query from a run) wins over the database and open layers saved in the browser.
  const wanted = initialLayer && layerNames.includes(initialLayer) && database !== "all" ? initialLayer : database;
  const db = wanted === "all" || layerNames.includes(wanted) || !tables.length ? wanted : "all";
  useEffect(() => {
    if (initialLayer) setExpanded((x) => ({ ...x, [initialLayer]: true }));
  }, [initialLayer, setExpanded]);
  const groups = useMemo(() => browserLayers(tables, filter, db, hideEmpty), [tables, filter, db, hideEmpty]);
  const filtering = filter.trim().length > 0;
  const isExpanded = (layer: string) =>
    db !== "all" || filtering || (expanded[layer] ?? (initialLayer ? layer === initialLayer : layer === "datalake"));
  const shownCount = groups.reduce((n, g) => n + g.tables.length, 0);
  const hidden = groups.reduce((n, g) => n + g.total - g.written, 0); // in the database picked
  return (
    <Card className="flex max-h-[calc(100vh-11rem)] flex-col self-start @3xl/query:sticky @3xl/query:top-4" data-testid="table-browser">
      <CardHeader className="flex-col items-stretch gap-2 py-3">
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-1.5">
            <Database className="size-4 text-muted-foreground" /> Tables
          </CardTitle>
          <div className="flex items-center gap-1">
            <span className="text-xs text-muted-foreground">
              {written} of {tables.length} with data
            </span>
            <Button variant="ghost" size="icon" className="size-7" aria-label="Hide the table list" title="Hide the table list" onClick={onHide}>
              <PanelLeftClose className="size-4" />
            </Button>
          </div>
        </div>
        <div className="space-y-1">
          <Label htmlFor="query-database">Database</Label>
          <NativeSelect id="query-database" aria-label="Database" value={db} onChange={(e) => setDatabase(e.target.value)} className="h-8 text-[13px]">
            <option value="all">All layers ({tables.length})</option>
            {browserLayers(tables, "", "all", false).map((g) => (
              <option key={g.layer} value={g.layer}>
                {g.layer} ({g.written} of {g.total} with data)
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="relative">
          <Search className="pointer-events-none absolute top-2 left-2 size-4 text-muted-foreground" />
          <Input aria-label="Filter tables" placeholder="Filter tables or columns" value={filter} onChange={(e) => setFilter(e.target.value)} className="pl-7" />
        </div>
        <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
          <Checkbox checked={hideEmptyPref} onChange={(e) => setHideEmpty(e.target.checked)} aria-label="Hide tables without data" />
          Hide tables without data
          {hideEmpty && hidden > 0 && <span className="ml-auto tabular-nums">{hidden} hidden</span>}
        </label>
      </CardHeader>
      <div className="min-h-0 flex-1 overflow-auto px-2 py-2">
        <ErrorState error={error} />
        {loading && <div className="px-3 py-2 text-xs text-muted-foreground">Loading tables…</div>}
        {!loading && tables.length > 0 && written === 0 && (
          <div className="mx-1 mb-2 rounded-md bg-muted/60 px-2.5 py-2 text-xs text-muted-foreground">
            No table has data yet. Run an object with <b>Run now</b>, or a model with <b>Run locally</b>, then query it here.
          </div>
        )}
        {!loading && tables.length > 0 && shownCount === 0 && (
          <div className="px-3 py-2 text-xs text-muted-foreground">{filtering ? "No table or column matches the filter." : "No tables to show."}</div>
        )}
        {groups.map((g) => {
          const layerOpen = isExpanded(g.layer);
          if (filtering && !g.tables.length) return null;
          return (
            <div key={g.layer} className="mb-1" data-testid="query-layer">
              {db === "all" && (
                <button
                  onClick={() => setExpanded((x) => ({ ...x, [g.layer]: !layerOpen }))}
                  aria-expanded={layerOpen}
                  aria-label={`${layerOpen ? "Collapse" : "Expand"} ${g.layer}`}
                  disabled={filtering}
                  className="sticky top-0 z-10 flex w-full cursor-pointer items-center gap-1.5 rounded-md bg-card px-1 py-1.5 text-left hover:bg-accent disabled:cursor-default"
                >
                  <ChevronRight className={cn("size-3.5 text-muted-foreground transition-transform", layerOpen && "rotate-90")} />
                  <Database className="size-3.5 text-muted-foreground" />
                  <span className="flex-1 text-[11px] font-semibold tracking-wider text-muted-foreground uppercase">{g.layer}</span>
                  <span className="rounded-full bg-muted px-1.5 text-[11px] text-muted-foreground tabular-nums" title={`${g.written} of ${g.total} tables have data`}>
                    {filtering || hideEmpty ? g.tables.length : g.total}
                  </span>
                </button>
              )}
              {layerOpen &&
                g.tables.map((t) => {
                  const isOpen = open[t.name] ?? false;
                  return (
                    <div key={t.name} data-testid="query-table" className={cn(db === "all" && "ml-3")}>
                      <div
                        className={cn(
                          "group flex items-center gap-1 rounded-md px-1 py-1 text-[13px] hover:bg-accent",
                          !t.exists && "text-muted-foreground",
                        )}
                      >
                        <button
                          aria-label={`${isOpen ? "Hide" : "Show"} columns of ${t.name}`}
                          onClick={() => setOpen((o) => ({ ...o, [t.name]: !isOpen }))}
                          className="cursor-pointer rounded p-0.5 text-muted-foreground hover:text-foreground disabled:opacity-30"
                          disabled={!t.exists}
                        >
                          <ChevronRight className={cn("size-3.5 transition-transform", isOpen && "rotate-90")} />
                        </button>
                        <Table2 className="size-3.5 shrink-0 text-muted-foreground" />
                        <button
                          className="flex min-w-0 flex-1 cursor-pointer text-left font-mono text-xs"
                          title={t.exists ? `Insert ${t.name}${t.latest_only ? `. It keeps old versions. For the latest rows only: WHERE ${t.latest_only}` : ""}` : `${t.name}: no data yet`}
                          onClick={() => onInsert(t.name)}
                        >
                          {/* The end always shows: a table and its change list differ only there. */}
                          <span className="truncate">{t.table.slice(0, -NAME_END)}</span>
                          <span className="shrink-0">{t.table.slice(-NAME_END)}</span>
                        </button>
                        {t.exists ? (
                          <>
                            {t.latest_only && <span className="text-[11px] text-muted-foreground">history</span>}
                            <span className="text-[11px] text-muted-foreground tabular-nums">{t.rows?.toLocaleString() ?? "?"}</span>
                            <button
                              aria-label={`Preview ${t.name}`}
                              title="SELECT * … LIMIT 100"
                              onClick={() => onPreview(t)}
                              className="cursor-pointer rounded p-0.5 text-muted-foreground opacity-60 group-hover:opacity-100 hover:text-primary"
                            >
                              <Play className="size-3.5" />
                            </button>
                          </>
                        ) : (
                          <span className="text-[11px]">no data</span>
                        )}
                      </div>
                      {isOpen && (
                        <div className="mb-1 ml-6 border-l pl-2">
                          <div className="flex items-center gap-2 py-0.5 text-[11px] text-muted-foreground">
                            <a href={t.kind === "model" ? href.model(domain, t.ref) : href.object(domain, t.ref)}>
                              {t.kind === "model" ? "model" : "object"} {t.ref}
                            </a>
                            {t.updated && <span>· {formatTime(t.updated)}</span>}
                          </div>
                          {t.columns.map((c) => (
                            <button
                              key={c.name}
                              onClick={() => onInsert(c.name)}
                              title={`Insert ${c.name}`}
                              className="flex w-full cursor-pointer items-center justify-between gap-2 rounded px-1 py-px text-left hover:bg-accent"
                            >
                              <span className={cn("truncate font-mono text-[11px]", standard.includes(c.name) && "text-muted-foreground")}>
                                {c.name}
                              </span>
                              <span className="shrink-0 font-mono text-[10px] text-muted-foreground">{c.type}</span>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              {layerOpen && !g.tables.length && !filtering && (
                <div className={cn("px-2 py-1 text-[11px] text-muted-foreground", db === "all" && "ml-3")}>
                  {hideEmpty && g.total ? `${g.total} ${g.total === 1 ? "table" : "tables"}, none with data yet.` : "No tables."}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

function SavedQueries({
  domain,
  sql,
  scope,
  onScope,
  params,
  saved,
  loaded,
  onOpen,
  onSaved,
  onDeleted,
}: {
  domain: string;
  sql: string;
  scope: Scope;
  onScope: (s: Scope) => void;
  params: QueryParams;
  saved: SavedQuery[];
  loaded: SavedQuery | null;
  onOpen: (q: SavedQuery) => void;
  onSaved: (q: SavedQuery) => void;
  onDeleted: (id: string) => void;
}) {
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const pageScope = scopeFor(domain, params);
  const scopes: Scope[] = [pageScope, ...(scope.kind !== pageScope.kind || scope.ref !== pageScope.ref ? [scope] : [])];
  if (!scopes.some((s) => s.kind === "domain")) scopes.push({ kind: "domain", ref: domain });
  const here = saved.filter((q) => q.scope.kind === scope.kind && q.scope.ref === scope.ref);
  const list = showAll ? saved : here;

  const submit = async (update: boolean) => {
    setBusy(true);
    setError(null);
    try {
      const body = { name: name || loaded?.name || "", sql, kind: scope.kind, ref: scope.kind === "domain" ? null : scope.ref };
      const q = update && loaded ? await queryApi.update(domain, loaded.id, body) : await queryApi.save(domain, body);
      onSaved(q);
      setSaving(false);
      setName("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (q: SavedQuery) => {
    try {
      await queryApi.remove(domain, q.id);
      onDeleted(q.id);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Card>
      <CardHeader className="items-center py-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <FolderOpen className="size-4 shrink-0 text-muted-foreground" />
          <CardTitle className="whitespace-nowrap">Saved queries</CardTitle>
          <NativeSelect
            aria-label="Saved query scope"
            value={`${scope.kind}:${scope.ref}`}
            onChange={(e) => {
              const [kind, ...rest] = e.target.value.split(":");
              onScope({ kind: kind as QueryScopeKind, ref: rest.join(":") });
            }}
            className="h-7 w-auto max-w-full text-xs"
          >
            {scopes.map((s) => (
              <option key={`${s.kind}:${s.ref}`} value={`${s.kind}:${s.ref}`}>
                {scopeLabel(s)}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="ghost" size="sm" onClick={() => setShowAll((v) => !v)}>
            {showAll ? "Only this scope" : `All in domain (${saved.length})`}
          </Button>
          <Button variant="outline" size="sm" onClick={() => setSaving((v) => !v)} disabled={!sql.trim()}>
            <Save /> Save query
          </Button>
        </div>
      </CardHeader>
      {saving && (
        <div className="flex flex-wrap items-center gap-2 border-b px-5 py-2.5">
          <Input
            aria-label="Query name"
            placeholder={loaded?.name ?? "Name, such as Visa rows without a reference"}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="max-w-sm"
            autoFocus
          />
          <span className="text-xs text-muted-foreground">to {scopeLabel(scope).toLowerCase()}</span>
          <Button size="sm" onClick={() => submit(false)} disabled={busy || !(name || loaded?.name)}>
            {busy ? <Loader2 className="animate-spin" /> : <Save />} Save as new
          </Button>
          {loaded && (
            <Button size="sm" variant="outline" onClick={() => submit(true)} disabled={busy}>
              Update "{loaded.name}"
            </Button>
          )}
        </div>
      )}
      {error && <div className="border-b bg-danger-soft px-5 py-2 text-xs text-danger">{error}</div>}
      {list.length === 0 ? (
        <div className="px-5 py-3 text-xs text-muted-foreground">
          No saved queries for {scopeLabel(scope).toLowerCase()} yet. Save one to rerun it after the next local run.
        </div>
      ) : (
        <ul className="divide-y">
          {list.map((q) => (
            <li key={q.id} className={cn("flex items-center gap-3 px-5 py-2", loaded?.id === q.id && "bg-accent/50")}>
              <button className="min-w-0 flex-1 cursor-pointer text-left" onClick={() => onOpen(q)} title="Open and run">
                <div className="truncate text-[13px] font-medium">{q.name}</div>
                <div className="truncate font-mono text-[11px] text-muted-foreground">{q.sql.replace(/\s+/g, " ")}</div>
              </button>
              {showAll && <Badge tone="outline">{scopeLabel(q.scope)}</Badge>}
              <span className="hidden text-[11px] whitespace-nowrap text-muted-foreground sm:inline">{formatTime(q.updated)}</span>
              <Button variant="ghost" size="icon" className="size-7" aria-label={`Delete ${q.name}`} onClick={() => remove(q)}>
                <Trash2 className="size-3.5" />
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function Results({ result, error, running }: { result: QueryResult | null; error: string | null; running: boolean }) {
  const standard = useStandardNames();
  const download = () => {
    if (!result) return;
    const blob = new Blob([toCsv(result.columns.map((c) => c.name), result.rows)], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "query-result.csv";
    a.click();
    URL.revokeObjectURL(url);
  };
  if (error) {
    return (
      <Callout tone="bad" title="The query did not run">
        <span className="font-mono text-xs whitespace-pre-wrap">{error}</span>
      </Callout>
    );
  }
  if (!result) {
    return running ? (
      <Card className="flex items-center gap-2 px-5 py-6 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" /> Running…
      </Card>
    ) : (
      <EmptyState title="Run a query to see its rows" icon={<Table2 />}>
        Results show here with column types. Amounts stay exact and timestamps are UTC.
      </EmptyState>
    );
  }
  const total = result.total ?? result.row_count;
  return (
    <Card data-testid="query-results">
      <CardHeader className="items-center py-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <span className="text-sm font-semibold text-foreground">
            {result.truncated ? `First ${result.row_count.toLocaleString()} of ${total.toLocaleString()} rows` : `${total.toLocaleString()} ${total === 1 ? "row" : "rows"}`}
          </span>
          <span className="inline-flex items-center gap-1">
            <Clock className="size-3" /> {result.elapsed_ms} ms
          </span>
          {result.tables.length > 0 && (
            <span>
              read{" "}
              {result.tables.map((t, i) => (
                <span key={t.name}>
                  {i > 0 && ", "}
                  <Mono className="text-xs break-all">{t.name}</Mono>
                </span>
              ))}
            </span>
          )}
          <Badge tone="muted">{result.engine === "spark" ? "Spark tables" : "Local tables"}</Badge>
        </div>
        <Button variant="outline" size="sm" onClick={download} disabled={!result.rows.length}>
          <Download /> CSV
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {result.truncated && (
          <Callout tone="info" title={`Showing the first ${result.row_count.toLocaleString()} rows`}>
            Raise the row limit, or add a filter or an aggregate to see the rest.
          </Callout>
        )}
        {result.rows.length === 0 ? (
          <EmptyState title="No rows match" icon={<Search />}>
            The query ran and returned nothing. For a check that looks for broken rows, that is a pass.
          </EmptyState>
        ) : (
          <DataTable columns={result.columns.map((c) => c.name)} rows={result.rows} systemColumns={standard} />
        )}
      </CardContent>
    </Card>
  );
}
