// Code lists (D218): what each code of a source system means, once for the domain. A model joins to the published list.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, FileSpreadsheet, ListChecks, Plus, Rocket, Save, Search, Trash2 } from "lucide-react";
import { api, type CodeChange, type CodeListDetail } from "@/api";
import { AssetLock, lockKey } from "@/components/AssetLock";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { useSidebar } from "@/queries";
import { href } from "@/router";
import { listName, rowsOf, systemsOf, valuesOf, type CodeRow } from "./codeListEdit";

const SHOWN = 100; // rows of the form at once

export function CodeListsPage({ domain, list }: { domain: string; list: string | null }) {
  return list ? <OneList domain={domain} name={list} /> : <AllLists domain={domain} />;
}

const allKey = (domain: string) => ["domain", domain, "code-lists"];
const oneKey = (domain: string, list: string) => ["domain", domain, "code-list", list];

function StatusBadge({ status }: { status: string }) {
  if (status === "unreadable") return <Badge tone="bad">Cannot be read</Badge>;
  return status === "draft" ? <Badge tone="warn">Draft</Badge> : <Badge tone="good">Published</Badge>;
}

function AllLists({ domain }: { domain: string }) {
  const lists = useQuery({ queryKey: allKey(domain), queryFn: () => api.codeLists(domain) });
  const [name, setName] = useState("");
  if (lists.isLoading) return <PageSkeleton />;
  const taken = lists.data?.some((l) => l.list === listName(name));
  return (
    <div className="space-y-6">
      <PageHeader title="Code lists" description="Each source system has its own codes. A code list says once what they mean. All models of this domain can then use the same words." />
      <ErrorState error={lists.error} />
      <Card className="p-4">
        <form className="flex flex-wrap items-end gap-3" aria-label="Make a code list" onSubmit={(e) => { e.preventDefault(); if (listName(name) && !taken) window.location.hash = href.codeLists(domain, listName(name)); }}>
          <div className="w-80">
            <Label htmlFor="new-list">New code list</Label>
            <Input id="new-list" value={name} onChange={(e) => setName(e.target.value)} placeholder="Transaction type" className="mt-1" />
          </div>
          <Button type="submit" disabled={!listName(name) || taken}><Plus /> Make the list</Button>
          <p className="w-full text-xs text-muted-foreground">
            {taken ? "This domain has a list with this name. Choose another name." : listName(name) ? <>Its name will be <Mono className="text-xs">{listName(name)}</Mono>.</> : "Give it the name of what the codes say, for example Transaction type."}
          </p>
        </form>
      </Card>
      {lists.data && (lists.data.length ? (
        <Card className="overflow-x-auto">
          <Table>
            <TableHeader><TableRow><TableHead>Code list</TableHead><TableHead>Standard values</TableHead><TableHead>Source codes</TableHead><TableHead>Source systems</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
            <TableBody>
              {lists.data.map((l) => (
                <TableRow key={l.list}>
                  <TableCell>
                    <a href={href.codeLists(domain, l.list)}><Mono className="font-medium">{l.list}</Mono></a>
                    <div className="text-xs text-muted-foreground">{l.problem ?? l.description}</div>
                  </TableCell>
                  <TableCell>{l.values}</TableCell>
                  <TableCell>{l.codes}</TableCell>
                  <TableCell>{l.systems.join(", ") || "None yet"}</TableCell>
                  <TableCell><StatusBadge status={l.status} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      ) : <EmptyState icon={<ListChecks />} title="No code list yet">Make the first one above. You can type the codes, or read them from an Excel file.</EmptyState>)}
    </div>
  );
}

function OneList({ domain, name }: { domain: string; name: string }) {
  const one = useQuery({ queryKey: oneKey(domain, name), queryFn: () => api.codeList(domain, name), retry: false,
    staleTime: Infinity, gcTime: 0, refetchOnWindowFocus: false, refetchOnReconnect: false }); // read once, so nothing takes away what a person types
  if (one.isLoading) return <PageSkeleton />;
  const isNew = one.isError && /^404/.test(String((one.error as Error).message));
  if (one.isError && !isNew) return <ErrorState error={one.error} />;
  // A saved draft, a publish or a discard starts the form again with what the server has
  return <Editor key={one.dataUpdatedAt} domain={domain} name={name} data={one.data ?? null} />;
}

const blankRow = (): CodeRow => ({ value: "", meaning: "", codes: {} });

function Editor({ domain, name, data }: { domain: string; name: string; data: CodeListDetail | null }) {
  const client = useQueryClient();
  const side = useSidebar(domain);
  const [start] = useState(() => ({ description: data?.spec.description ?? "", rows: data ? rowsOf(data.spec.values) : [blankRow()] }));
  const [description, setDescription] = useState(start.description);
  const [rows, setRows] = useState(start.rows);
  const [more, setMore] = useState<string[]>([]); // source systems that have no code yet
  const [find, setFind] = useState("");
  const [shown, setShown] = useState(SHOWN);
  const dirty = description !== start.description || JSON.stringify(valuesOf(rows)) !== JSON.stringify(valuesOf(start.rows));
  const systems = [...new Set([...systemsOf(rows), ...more])];

  const took = (next: CodeListDetail | null) => {
    void client.invalidateQueries({ queryKey: allKey(domain) });
    void client.invalidateQueries({ queryKey: lockKey(domain, "code_list", name) });
    if (next) client.setQueryData(oneKey(domain, name), next);
    else { client.removeQueries({ queryKey: oneKey(domain, name) }); window.location.hash = href.codeLists(domain); }
  };
  const save = useMutation({ mutationFn: () => api.saveCodeList(domain, name, { description: description.trim() || null, values: valuesOf(rows) }), onSuccess: took });
  const act = useMutation({ mutationFn: (what: () => Promise<CodeListDetail | null>) => what(), onSuccess: took });
  const read = useMutation({ mutationFn: (file: File) => api.readCodesFromExcel(domain, file), onSuccess: (got) => { setRows(rowsOf(got.values)); setMore([]); setFind(""); } });
  const busy = save.isPending || act.isPending || read.isPending;

  const words = find.trim().toLowerCase();
  const match = rows.map((row, i) => ({ row, i })).filter(({ row }) => !words || [row.value, row.meaning, ...Object.values(row.codes)].some((t) => t.toLowerCase().includes(words)));
  const set = (i: number, change: Partial<CodeRow>) => setRows(rows.map((r, n) => (n === i ? { ...r, ...change } : r)));
  const others = (side.data?.systems ?? []).map((s) => s.name).filter((s) => !systems.includes(s));

  return (
    <div className="space-y-6">
      <PageHeader title={<>{name} {data ? <StatusBadge status={data.status} /> : <Badge tone="outline">New</Badge>}</>}
        description="The standard value, what it means, and the codes that each source system uses for it."
        actions={
          <div className="flex flex-wrap gap-2">
            {data && !dirty && <Button variant="outline" asChild><a href={api.codeListExcelUrl(domain, name)} download className="hover:no-underline"><Download /> Download as Excel</a></Button>}
            {data?.status === "draft" && !dirty && <Button variant="outline" disabled={busy} onClick={() => act.mutate(async () => (await api.discardCodeList(domain, name)).detail)}>Discard the draft</Button>}
            {data && !data.in_repo && data.used_by.length === 0 && data.has_published && !dirty && data.status !== "draft" && (
              <Button variant="outline" disabled={busy} onClick={() => act.mutate(async () => { await api.deleteCodeList(domain, name); return null; })}><Trash2 /> Delete the list</Button>
            )}
            <Button disabled={busy || !dirty} onClick={() => save.mutate()}><Save /> {save.isPending ? "Saving…" : "Save draft"}</Button>
          </div>
        } />
      <AssetLock domain={domain} kind="code_list" name={name} />
      <ErrorState error={save.error ?? act.error ?? read.error} />
      {data?.status === "draft" && !dirty && <BeforePublish data={data} busy={busy} onPublish={() => act.mutate(() => api.publishCodeList(domain, name))} />}
      {read.isSuccess && dirty && <Callout tone="info" icon={<FileSpreadsheet />} title="The rows below are from your Excel file">Look at them, then save the draft. They took the place of the rows that were here.</Callout>}

      <Card className="space-y-4 p-4">
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <Label htmlFor="about">What this list is about</Label>
            <Input id="about" value={description} onChange={(e) => setDescription(e.target.value)} className="mt-1" placeholder="The kinds of a payment transaction" />
          </div>
          <div>
            <Label htmlFor="excel">Read the rows from an Excel file</Label>
            <Input id="excel" type="file" accept=".xlsx" className="mt-1" disabled={busy} onChange={(e) => { const file = e.target.files?.[0]; if (file) read.mutate(file); e.target.value = ""; }} />
            <p className="mt-1 text-xs text-muted-foreground">
              One row for each code, with the headings Standard value, Meaning, Source system and Source code. In Excel, set the code column to Text, or 01 becomes 1.
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3 border-t pt-4">
          <div className="text-sm font-medium">Standard values ({valuesOf(rows).length})</div>
          {rows.length > 10 && (
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
              <Input value={find} onChange={(e) => { setFind(e.target.value); setShown(SHOWN); }} placeholder="Find a value, a meaning or a code" aria-label="Find a value, a meaning or a code" className="w-80 pl-8" />
            </div>
          )}
          <NativeSelect value="" onChange={(e) => setMore([...more, e.target.value])} className="ml-auto w-72" aria-label="Add a source system" disabled={others.length === 0}>
            <option value="">{others.length ? "+ Add a source system…" : "All source systems are here"}</option>
            {others.map((s) => <option key={s} value={s}>{s}</option>)}
          </NativeSelect>
        </div>
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="min-w-44">Standard value</TableHead>
                <TableHead className="min-w-64">Meaning</TableHead>
                {systems.map((s) => <TableHead key={s} className="min-w-44">Codes of {s}</TableHead>)}
                <TableHead className="w-10" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {match.slice(0, shown).map(({ row, i }) => (
                <TableRow key={i}>
                  <TableCell><Input value={row.value} onChange={(e) => set(i, { value: e.target.value })} className="font-mono" placeholder={i ? "" : "refund"} aria-label={`Standard value ${i + 1}`} /></TableCell>
                  <TableCell><Input value={row.meaning} onChange={(e) => set(i, { meaning: e.target.value })} placeholder={i ? "" : "Money goes back to the customer"} aria-label={`Meaning ${i + 1}`} /></TableCell>
                  {systems.map((s) => (
                    <TableCell key={s}><Input value={row.codes[s] ?? ""} onChange={(e) => set(i, { codes: { ...row.codes, [s]: e.target.value } })} className="font-mono" placeholder={i ? "" : "R, RF"} aria-label={`Codes of ${s} ${i + 1}`} /></TableCell>
                  ))}
                  <TableCell><Button size="icon" variant="ghost" onClick={() => setRows(rows.filter((_, n) => n !== i))} aria-label={`Remove row ${i + 1}`}><Trash2 /></Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button size="sm" variant="outline" onClick={() => { setFind(""); setRows([...rows, blankRow()]); setShown(Math.max(shown, rows.length + 1)); }}><Plus /> Add a standard value</Button>
          {match.length > shown && <Button size="sm" variant="ghost" onClick={() => setShown(shown + SHOWN)}>Show {Math.min(SHOWN, match.length - shown)} more of {match.length - shown}</Button>}
          <p className="text-xs text-muted-foreground">
            {systems.length ? "Put a comma between two codes. R and r are two different codes. A code with a comma in it goes in quotes." : "Add a source system to give its codes."}
          </p>
        </div>
      </Card>
      {data && data.status === "published" && <UsedBy data={data} domain={domain} />}
      {data && data.versions.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Version {data.versions.at(-1)!.version}, published {formatTime(data.versions.at(-1)!.published_at)}{data.versions.at(-1)!.published_by ? ` by ${data.versions.at(-1)!.published_by}` : ""}.
        </p>
      )}
    </div>
  );
}

function Changes({ title, rows, before }: { title: string; rows: CodeChange[]; before?: boolean }) {
  if (!rows.length) return null;
  return (
    <div>
      <div className="font-medium">{title} ({rows.length})</div>
      <ul className="mt-1 space-y-0.5">
        {rows.slice(0, 10).map((r) => (
          <li key={`${r.system}/${r.code}`}>
            <Mono className="text-xs">{r.code}</Mono> of {r.system}: {before && r.before !== r.value ? `${r.before} is now ${r.value}` : before ? `${r.value}, with another meaning` : r.value}
          </li>
        ))}
        {rows.length > 10 && <li className="text-muted-foreground">and {rows.length - 10} more</li>}
      </ul>
    </div>
  );
}

function BeforePublish({ data, busy, onPublish }: { data: CodeListDetail; busy: boolean; onPublish: () => void }) {
  const d = data.difference;
  const same = !d || d.new.length + d.gone.length + d.changed.length === 0;
  const again = data.used_by.filter((u) => u.checks_changed_rows).map((u) => u.model);
  return (
    <Card className="space-y-3 p-4 text-sm" role="region" aria-label="Before you publish">
      <div className="flex flex-wrap items-center gap-3">
        <div>
          <div className="font-medium">Before you publish</div>
          <p className="text-muted-foreground">Models use the published list only. {data.has_published ? "This is what changes." : "This is the first version."}</p>
        </div>
        <Button className="ml-auto" disabled={busy || data.missing.length > 0} onClick={onPublish}><Rocket /> Publish</Button>
      </div>
      {data.has_published && (same ? <p>No code gets another value.</p> : (
        <div className="grid gap-4 md:grid-cols-3">
          <Changes title="New codes" rows={d.new} />
          <Changes title="Codes that go away" rows={d.gone} />
          <Changes title="Changed" rows={d.changed} before />
        </div>
      ))}
      {data.missing.length > 0 && (
        <Callout tone="bad" icon={<AlertTriangle />} title="You cannot publish this list yet">
          It has no codes for a source system that a model reads: {data.missing.join("; ")}. Add the codes, or change the model first.
        </Callout>
      )}
      {data.used_by.length > 0 && (
        <Callout tone="warn" icon={<AlertTriangle />} title={`${data.used_by.length === 1 ? "1 model uses" : `${data.used_by.length} models use`} this list: ${data.used_by.map((u) => u.model).join(", ")}`}>
          For {data.used_by.length === 1 ? "it" : "each of them"}, a change here is a change of the logic. Run {data.used_by.length === 1 ? "it" : "them"} after the publish to get the new values.
          {again.length > 0 && ` ${again.join(", ")} builds only changed rows, so run Check changed rows there again first.`}
        </Callout>
      )}
    </Card>
  );
}

function UsedBy({ data, domain }: { data: CodeListDetail; domain: string }) {
  return (
    <Card className="p-4 text-sm">
      <div className="font-medium">Models that use this list ({data.used_by.length})</div>
      {data.used_by.length === 0 && <p className="text-muted-foreground">None yet. On the last step of a model, add a column from this list.</p>}
      <ul className="mt-1 space-y-1">
        {data.used_by.map((u) => (
          <li key={u.model}>
            <a href={href.model(domain, u.model)}><Mono>{u.model}</Mono></a> ({u.layer}): {u.columns.map((c) => `${c.column} from the codes of ${c.system}`).join(", ")}
          </li>
        ))}
      </ul>
    </Card>
  );
}
