import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Database, DatabaseZap, Download, KeyRound, Play, Plug, Plus, RefreshCw, Search, Shuffle, XCircle } from "lucide-react";
import { api, type ConnectionPayload, type DbTable, type TableImportResult } from "@/api";
import { METHOD_NAME_HINT, methodOnlyName } from "@/workspace";
import { ConnectionFields, emptyForm, missing, toPayload, TypeBadge, useDatabaseTypes, type ConnForm } from "./ConnectionForm";
import { Callout, EmptyState, ErrorState, Mono } from "@/components/page";
import { RunStatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, Label, NativeSelect } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { href } from "@/router";

const errText = (e: unknown) => (e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
export const tableKey = (t: { schema: string; table: string }) => `${t.schema}.${t.table}`;

/** Tables that can still be imported: not in PRISM yet and without an open draft. */
export function importable(tables: DbTable[]): DbTable[] {
  return tables.filter((t) => !t.object && !t.draft_id);
}

export function filterTables(tables: DbTable[], q: string, schema: string): DbTable[] {
  const needle = q.trim().toLowerCase();
  return tables.filter((t) => (!schema || t.schema === schema) && (!needle || tableKey(t).toLowerCase().includes(needle)));
}

function useInvalidateDomain(domain: string) {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["domain", domain] });
}

export function ConnectionCard({ domain, system }: { domain: string; system: string }) {
  const conn = useQuery({ queryKey: ["domain", domain, "system", system, "connection"], queryFn: () => api.connection(domain, system) });
  const types = useDatabaseTypes();
  const invalidate = useInvalidateDomain(domain);
  const [form, setForm] = useState<ConnForm | null>(null);
  const test = useMutation({ mutationFn: (p: ConnectionPayload | null) => api.testConnection(domain, system, p) });
  const done = () => {
    setForm(null);
    test.mutate(null);
    invalidate();
  };
  const save = useMutation({
    mutationFn: (f: ConnForm) =>
      f.mode === "sample" ? api.useSampleDb(domain, system) : api.saveConnection(domain, system, toPayload(f, types.data ?? [])),
    onSuccess: done,
  });
  const changes = useMutation({ mutationFn: () => api.sampleChanges(domain, system), onSuccess: invalidate });

  if (conn.error) return <ErrorState error={conn.error} />;
  if (!conn.data) return <Skeleton className="h-40" />;
  const c = conn.data;
  const editing = form ?? (!c.configured ? emptyForm(null, true) : null);
  const todo = editing ? missing(editing, types.data ?? []) : [];

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div>
          <CardTitle className="flex items-center gap-2">
            <Plug className="size-4 text-primary" /> Connection
            {c.configured ? <Badge tone="good">Configured</Badge> : <Badge tone="warn">Not set</Badge>}
            {c.is_sample && <Badge tone="info">Sample database</Badge>}
            {c.details && <TypeBadge dbType={c.details.db_type} />}
          </CardTitle>
          <CardDescription>
            Saved to <Mono className="text-xs">.env</Mono> as <Mono className="text-xs">{c.connection_ref}</Mono>. Specs only name the variable,
            and passwords are never shown again.
          </CardDescription>
        </div>
        <div className="flex shrink-0 flex-wrap justify-end gap-2">
          {c.configured && (
            <Button variant="outline" size="sm" onClick={() => test.mutate(null)} disabled={test.isPending}>
              <RefreshCw className={test.isPending ? "animate-spin" : ""} /> Test connection
            </Button>
          )}
          {c.configured && !form && (
            <Button variant="outline" size="sm" onClick={() => setForm(emptyForm(c.details, c.is_sample))}>
              <KeyRound /> Change
            </Button>
          )}
        </div>
      </CardHeader>
      <div className="space-y-3 px-5 pb-5">
        {c.configured && (
          <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-sm">
            <span>
              <span className="text-muted-foreground">Target </span>
              <Mono>{c.label}</Mono>
            </span>
            {c.details && !["none", ""].includes(c.details.auth) && (
              <span>
                <span className="text-muted-foreground">Sign-in </span>
                <Mono>
                  {c.details.auth}
                  {c.details.username ? ` as ${c.details.username}` : ""}
                </Mono>
              </span>
            )}
            <span>
              <span className="text-muted-foreground">From </span>
              <Mono>{c.source === "env" ? `environment variable ${c.connection_ref}` : ".env file"}</Mono>
            </span>
          </div>
        )}
        {editing && (
          <div className="space-y-3 rounded-lg border p-3">
            <ConnectionFields form={editing} onChange={setForm} />
            <div className="flex flex-wrap items-center gap-2 border-t pt-3">
              <Button
                variant="outline"
                onClick={() => test.mutate(editing.mode === "sample" ? null : toPayload(editing, types.data ?? []))}
                disabled={todo.length > 0 || test.isPending || (editing.mode === "sample" && !c.is_sample)}
              >
                Test
              </Button>
              <Button onClick={() => save.mutate(editing)} disabled={todo.length > 0 || save.isPending}>
                {editing.mode === "sample" ? <><DatabaseZap /> Use the sample database</> : "Save connection"}
              </Button>
              {form && c.configured && (
                <Button variant="ghost" onClick={() => setForm(null)}>
                  Cancel
                </Button>
              )}
              {todo.length > 0 && <span className="text-xs text-muted-foreground">Still needed: {todo.join(", ")}</span>}
            </div>
          </div>
        )}
        {save.error && <ErrorState error={new Error(errText(save.error))} />}
        {test.data && (
          <Callout tone={test.data.ok ? "good" : "bad"} icon={test.data.ok ? <CheckCircle2 /> : <XCircle />} title={test.data.message}>
            {test.data.ok && test.data.schemas && <>Schemas: {test.data.schemas.join(", ")}</>}
          </Callout>
        )}
        {c.is_sample && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <Button variant="outline" size="sm" onClick={() => changes.mutate()} disabled={changes.isPending}>
              <Shuffle /> Simulate source changes
            </Button>
            {changes.data ? (
              <span>
                Updated {changes.data.updated} and added {changes.data.inserted} rows across {changes.data.tables} tables. Run an incremental object to load
                them.
              </span>
            ) : (
              <span>Updates and adds rows in the sample database, so the next incremental run has changes to load.</span>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

function TableStatus({ domain, t }: { domain: string; t: DbTable }) {
  if (t.object)
    return (
      <a href={href.object(domain, t.object)}>
        <Badge tone="good">In PRISM · {t.object}</Badge>
      </a>
    );
  if (t.draft_id && t.draft_object)
    return (
      <a href={href.edit(domain, t.draft_object)}>
        <Badge tone="info">Draft · {t.draft_object}</Badge>
      </a>
    );
  return <Badge tone="outline">New</Badge>;
}

function ImportResults({ domain, results }: { domain: string; results: TableImportResult[] }) {
  const failed = results.filter((r) => r.status === "error" || (r.run && !["succeeded", "skipped_already_loaded", "waiting_in_staging"].includes(r.run.status)));
  return (
    <Callout
      tone={failed.length ? "warn" : "good"}
      icon={<Download />}
      title={`Imported ${results.filter((r) => r.status === "drafted" || r.status === "published").length} of ${results.length} tables`}
    >
      <ul className="mt-1 space-y-1">
        {results.map((r) => (
          <li key={tableKey(r)} className="flex flex-wrap items-center gap-2">
            <Mono className="text-xs">{tableKey(r)}</Mono>
            <span className="text-muted-foreground">→</span>
            {r.object ? (
              <a href={r.status === "drafted" ? href.edit(domain, r.object) : href.object(domain, r.object)} className="font-mono text-xs">
                {r.object}
              </a>
            ) : null}
            <span className="text-xs text-muted-foreground">{r.message}</span>
            {r.run && <RunStatusBadge status={r.run.status} />}
          </li>
        ))}
      </ul>
    </Callout>
  );
}

export function TablesCard({ domain, system }: { domain: string; system: string }) {
  const conn = useQuery({ queryKey: ["domain", domain, "system", system, "connection"], queryFn: () => api.connection(domain, system) });
  const configured = !!conn.data?.configured;
  const tables = useQuery({
    queryKey: ["domain", domain, "system", system, "tables"],
    queryFn: () => api.tables(domain, system),
    enabled: configured,
    retry: false,
  });
  const invalidate = useInvalidateDomain(domain);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [q, setQ] = useState("");
  const [schema, setSchema] = useState("");
  const run = useMutation({
    mutationFn: (opts: { publish?: boolean; run?: boolean }) =>
      api.importTables(
        domain,
        system,
        (tables.data?.tables ?? []).filter((t) => selected.has(tableKey(t))).map((t) => ({ schema: t.schema, table: t.table })),
        opts,
      ),
    onSuccess: () => {
      setSelected(new Set());
      invalidate();
    },
  });

  const all = tables.data?.tables ?? [];
  const visible = useMemo(() => filterTables(all, q, schema), [all, q, schema]);
  const schemas = [...new Set(all.map((t) => t.schema))].sort();
  const visibleNew = importable(visible);
  const allPicked = visibleNew.length > 0 && visibleNew.every((t) => selected.has(tableKey(t)));
  const toggle = (key: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const toggleAll = () =>
    setSelected((s) => {
      const next = new Set(s);
      visibleNew.forEach((t) => (allPicked ? next.delete(tableKey(t)) : next.add(tableKey(t))));
      return next;
    });

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div>
          <CardTitle className="flex items-center gap-2">
            <Database className="size-4 text-primary" /> Tables in the database
            {all.length > 0 && <Badge tone="muted">{all.length}</Badge>}
          </CardTitle>
          <CardDescription>
            Pick tables to import. PRISM writes a draft spec for each one from its columns, types, blank rules and key. Review it in the spec editor.
          </CardDescription>
        </div>
        {configured && (
          <Button variant="outline" size="sm" onClick={() => tables.refetch()} disabled={tables.isFetching}>
            <RefreshCw className={tables.isFetching ? "animate-spin" : ""} /> Refresh
          </Button>
        )}
      </CardHeader>
      {!configured ? (
        <div className="px-5 pb-5">
          <EmptyState title="No connection yet" icon={<Plug />}>
            Set the connection above, or use the sample database, to list its tables.
          </EmptyState>
        </div>
      ) : tables.error ? (
        <div className="px-5 pb-5">
          <ErrorState error={tables.error} />
        </div>
      ) : !tables.data ? (
        <div className="px-5 pb-5">
          <Skeleton className="h-48" />
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 border-y px-5 py-3">
            <div className="relative w-full max-w-xs">
              <Search className="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
              <Input className="pl-8" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter tables" aria-label="Filter tables" />
            </div>
            <NativeSelect className="w-40" value={schema} onChange={(e) => setSchema(e.target.value)} aria-label="Schema">
              <option value="">Any schema</option>
              {schemas.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </NativeSelect>
            <span className="text-xs text-muted-foreground">{importable(all).length} not in PRISM yet</span>
            <div className="ml-auto flex flex-wrap gap-2">
              <Button variant="outline" disabled={!selected.size || run.isPending} onClick={() => run.mutate({})}>
                <Plus /> Import {selected.size || ""} as drafts
              </Button>
              <Button disabled={!selected.size || run.isPending} onClick={() => run.mutate({ publish: true, run: true })}>
                <Play className={run.isPending ? "animate-pulse" : ""} /> {run.isPending ? "Importing…" : `Import, publish and run ${selected.size || ""}`}
              </Button>
            </div>
          </div>
          {(run.data || run.error) && (
            <div className="border-b px-5 py-3">
              {run.error ? <ErrorState error={new Error(errText(run.error))} /> : run.data && <ImportResults domain={domain} results={run.data.results} />}
            </div>
          )}
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-10">
                  <Checkbox checked={allPicked} onChange={toggleAll} disabled={!visibleNew.length} aria-label="Select all new tables" />
                </TableHead>
                <TableHead>Table</TableHead>
                <TableHead>Primary key</TableHead>
                <TableHead className="text-right">Columns</TableHead>
                <TableHead className="text-right">Rows</TableHead>
                <TableHead>In PRISM</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {visible.map((t) => {
                const key = tableKey(t);
                const canPick = !t.object && !t.draft_id;
                return (
                  <TableRow key={key} className={canPick ? "cursor-pointer" : undefined} onClick={() => canPick && toggle(key)}>
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <Checkbox checked={selected.has(key)} disabled={!canPick} onChange={() => toggle(key)} aria-label={`Select ${key}`} />
                    </TableCell>
                    <TableCell>
                      <Mono className="text-muted-foreground">{t.schema}.</Mono>
                      <Mono className="font-medium">{t.table}</Mono>
                      {t.kind === "view" && <Badge tone="muted" className="ml-2">view</Badge>}
                    </TableCell>
                    <TableCell>
                      {t.primary_key.length ? <Mono className="text-xs">{t.primary_key.join(", ")}</Mono> : <span className="text-xs text-warning">none</span>}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{t.columns}</TableCell>
                    <TableCell className="text-right tabular-nums">{t.rows.toLocaleString()}</TableCell>
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <TableStatus domain={domain} t={t} />
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          {visible.length === 0 && (
            <div className="p-5">
              <EmptyState title="No tables match these filters" />
            </div>
          )}
        </>
      )}
    </Card>
  );
}

export function DatabaseTab({ domain, system }: { domain: string; system: string }) {
  return (
    <div className="space-y-4">
      <ConnectionCard domain={domain} system={system} />
      <TablesCard domain={domain} system={system} />
    </div>
  );
}

/** Add a database source system: a name, the database type, where it is and how to sign in (D55). */
export function AddDatabaseSource({ domain, onClose }: { domain: string; onClose: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [form, setForm] = useState<ConnForm>(() => emptyForm(null, true));
  const types = useDatabaseTypes();
  const invalidate = useInvalidateDomain(domain);
  const test = useMutation({ mutationFn: () => api.testNewConnection(toPayload(form, types.data ?? [])) });
  const add = useMutation({
    mutationFn: () => api.addSystem(domain, { name: name.trim(), description, ...toPayload(form, types.data ?? []) }),
    onSuccess: (c) => {
      invalidate();
      window.location.hash = href.system(domain, c.system, "database");
    },
  });
  const methodName = methodOnlyName(name.trim());
  const validName = /^[a-z][a-z0-9_]*$/.test(name.trim()) && !methodName;
  const todo = [...(validName ? [] : ["source system name"]), ...missing(form, types.data ?? [])];
  return (
    <Card className="border-primary/30">
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <Database className="size-4 text-primary" /> Add a database source
          </CardTitle>
          <CardDescription>Pick the database type and how to sign in, test it, then choose the tables to bring into PRISM.</CardDescription>
        </div>
      </CardHeader>
      <div className="space-y-4 px-5 pb-5">
        <div className="grid gap-3 md:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="sys-name">Source system name</Label>
            <Input id="sys-name" className="font-mono" value={name} onChange={(e) => setName(e.target.value)} placeholder="erp_core" aria-invalid={!!name && !validName} />
            {methodName ? (
              <p className="text-xs text-danger">{METHOD_NAME_HINT}.</p>
            ) : (
              <p className="text-xs text-muted-foreground">
                The business system this database belongs to, in snake_case. The method is a database extract (JDBC); the connection is kept in .env as PRISM_{(name.trim() || "name").toUpperCase()}_URL.
              </p>
            )}
          </div>
          <div className="space-y-1">
            <Label htmlFor="sys-desc">Description</Label>
            <Input id="sys-desc" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this database holds" />
          </div>
        </div>
        <ConnectionFields form={form} onChange={(f) => { setForm(f); test.reset(); }} />
        {test.data && (
          <Callout tone={test.data.ok ? "good" : "bad"} icon={test.data.ok ? <CheckCircle2 /> : <XCircle />} title={test.data.message}>
            {test.data.ok && test.data.schemas && <>Schemas: {test.data.schemas.join(", ")}</>}
          </Callout>
        )}
        {add.error && <ErrorState error={new Error(errText(add.error))} />}
        <div className="flex flex-wrap items-center gap-2">
          {form.mode !== "sample" && (
            <Button variant="outline" onClick={() => test.mutate()} disabled={missing(form, types.data ?? []).length > 0 || test.isPending}>
              <RefreshCw className={test.isPending ? "animate-spin" : ""} /> Test connection
            </Button>
          )}
          <Button onClick={() => add.mutate()} disabled={todo.length > 0 || add.isPending}>
            <Plus /> Add source
          </Button>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          {todo.length > 0 && <span className="text-xs text-muted-foreground">Still needed: {todo.join(", ")}</span>}
        </div>
      </div>
    </Card>
  );
}
