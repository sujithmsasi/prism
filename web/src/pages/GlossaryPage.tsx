// The business glossary (D195): the rules of every column, the business terms, and the Excel sheet for the data catalogue.
// Core works out what a column inherits. The page shows where each value comes from and keeps what a person writes.
import { Fragment, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, BookA, Check, Download, KeyRound, Pencil, Plus, Sparkles, Trash2 } from "lucide-react";
import {
  api, type GlossaryChanges, type GlossaryColumn, type GlossaryDetails, type GlossaryOverview, type GlossaryRule, type GlossaryRuleName,
  type GlossaryTable, type GlossaryTerm,
} from "@/api";
import { LAYER_LABEL } from "@/components/LineageMap";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Field, STATUS_LABEL, TermForm } from "@/components/TermForm";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { href } from "@/router";

const TO_CONFIRM = "To Be Confirmed";
const RULE_LABEL: Record<GlossaryRuleName, string> = {
  description: "Description", classification: "Classification", cde: "Critical data element (CDE)", level: "Criticality level",
  term: "Business term", calculation: "Calculation",
};
export const DETAIL_LABEL: Record<keyof GlossaryDetails, string> = {
  master_layer: "Master layer", data_owner: "Data owner", technical_stewards: "Technical stewards", business_stewards: "Business stewards",
  data_science_lead: "Data science lead",
};

const shortName = (table: string) => table.split("@")[0]!.split(".").slice(1).join(".");

/** In a few words, where a value comes from. Nothing for a value a person wrote or the spec has. */
export function origin(rule: GlossaryRule<unknown>): string | null {
  if (rule.by === "inherited" && rule.source) return `From ${shortName(rule.source.table)}.${rule.source.column}`;
  if (rule.by === "agent") return "Agent draft";
  if (rule.by === "prism" && !rule.checked) return "Suggested by PRISM";
  return null;
}

function Origin({ domain, rule }: { domain: string; rule: GlossaryRule<unknown> }) {
  const text = origin(rule);
  if (!text && !rule.stale) return null;
  return (
    <div className="mt-0.5 text-[11px] text-muted-foreground" title={rule.reason ?? undefined}>
      {rule.stale && <span className="text-warning">Look again. </span>}
      {rule.source ? <a href={href.glossary(domain, rule.source.table)} className="break-all text-muted-foreground underline underline-offset-2">{text}</a> : <span className={cn(rule.by === "agent" && "text-primary")}>{text}</span>}
    </div>
  );
}

const Unknown = () => <span className="text-xs text-warning">{TO_CONFIRM}</span>;

function useGlossarySave(domain: string, table: string) {
  const client = useQueryClient();
  return (saved: GlossaryTable) => {
    client.setQueryData(["domain", domain, "glossary", "table", table], saved);
    void client.invalidateQueries({ queryKey: ["domain", domain, "glossary"], predicate: (q) => q.queryKey[4] !== table });
  };
}

// The rules of one column ----------------------------------------------------------------------------------------

type RuleTexts = Record<GlossaryRuleName, string>;

/** Only what the person changed since the form was opened is sent. So an inherited value stays inherited, and a draft that came in later is not taken away. */
export function changesOf(start: RuleTexts, form: RuleTexts): GlossaryChanges {
  const out: GlossaryChanges = {};
  for (const rule of Object.keys(form) as GlossaryRuleName[]) {
    if (form[rule] === start[rule]) continue;
    out[rule] = form[rule].trim() === "" ? null : rule === "cde" ? form[rule] === "yes" : form[rule].trim();
  }
  return out;
}

export const textsOf = (c: GlossaryColumn): RuleTexts => ({
  description: c.rules.description.value ?? "", classification: c.rules.classification.value ?? "", cde: c.rules.cde.value ? "yes" : "no",
  level: c.rules.level.value ?? "", term: c.rules.term.value ?? "", calculation: c.rules.calculation.value ?? "",
});

function ColumnEditor({ domain, data, column, onClose }: { domain: string; data: GlossaryTable; column: GlossaryColumn; onClose: () => void }) {
  const [start] = useState(() => textsOf(column));
  const [form, setForm] = useState(start);
  const done = useGlossarySave(domain, data.table.id);
  const save = useMutation({
    mutationFn: (changes: GlossaryChanges) => api.saveGlossaryColumn(domain, data.table.id, column.name, changes),
    onSuccess: (saved) => { done(saved); onClose(); },
  });
  const set = (r: GlossaryRuleName) => (e: { target: { value: string } }) => setForm({ ...form, [r]: e.target.value });
  const model = data.table.kind === "model";
  const mine = (Object.keys(RULE_LABEL) as GlossaryRuleName[]).filter((r) => column.rules[r].by === "person");
  const changes = changesOf(start, form);
  const stale = Object.values(column.rules).some((r) => r.stale);
  const right = useMutation({
    mutationFn: () => api.acceptGlossary(domain, data.table.id, [column.name], true),
    onSuccess: (saved) => { done(saved); onClose(); },
  });
  const note = (r: GlossaryRuleName) => [origin(column.rules[r]), column.rules[r].reason].filter(Boolean).join(". ") || undefined;
  return (
    <form className="space-y-3 bg-muted/40 p-4" aria-label={`Rules of ${column.name}`} onSubmit={(e) => { e.preventDefault(); save.mutate(changes); }}>
      <div className="grid gap-3 md:grid-cols-2">
        <Field label={RULE_LABEL.description} wide note={note("description")}><Textarea value={form.description} onChange={set("description")} /></Field>
        <Field label={RULE_LABEL.classification} note={model ? note("classification") : <>It also decides what the AI sees, so <a href={href.edit(domain, data.table.object ?? data.table.name)}>change it in the spec</a>.</>}>
          <NativeSelect value={form.classification} onChange={set("classification")} disabled={!model}>
            {!form.classification && <option value="">{TO_CONFIRM}</option>}
            {data.labels.map((l) => <option key={l}>{l}</option>)}
          </NativeSelect>
        </Field>
        <Field label={RULE_LABEL.cde} note={note("cde")}>
          <NativeSelect value={form.cde} onChange={set("cde")}><option value="yes">Yes</option><option value="no">No</option></NativeSelect>
        </Field>
        <Field label={RULE_LABEL.level} note={form.cde === "yes" ? note("level") ?? "Tier 1: all business units, or sensitive data. Tier 2: more than one unit. Tier 3: one unit." : "Only a CDE has a level."}>
          <NativeSelect value={form.cde === "yes" ? form.level : ""} onChange={set("level")} disabled={form.cde !== "yes"}>
            <option value="">{form.cde === "yes" ? TO_CONFIRM : "None"}</option>
            {data.levels.map((l) => <option key={l}>{l}</option>)}
          </NativeSelect>
        </Field>
        <Field label={RULE_LABEL.term} note={<>{note("term")} <a href={href.terms(domain)}>See or add terms</a></>}>
          <NativeSelect value={form.term} onChange={set("term")}>
            <option value="">None</option>
            {data.terms.filter((t) => t.status !== "retired" || t.id === start.term).map((t) => <option key={t.id} value={t.id}>{t.name}{t.status === "draft" ? " (draft)" : t.status === "retired" ? " (retired)" : ""}</option>)}
          </NativeSelect>
        </Field>
        {model && <Field label={RULE_LABEL.calculation} wide note={column.calculation_needed ? "Needed for this column. Write it in plain words." : note("calculation")}><Textarea value={form.calculation} onChange={set("calculation")} /></Field>}
      </div>
      <ErrorState error={save.error ?? right.error} />
      <div className="flex flex-wrap items-center gap-2">
        {stale && (
          <Button type="button" size="sm" variant="outline" disabled={right.isPending || Object.keys(changes).length > 0} title="You looked at the marked values, and they are still right" onClick={() => right.mutate()}>
            <Check /> Still right
          </Button>
        )}
        <Button type="submit" size="sm" disabled={save.isPending || Object.keys(changes).length === 0}>{save.isPending ? "Saving…" : "Save"}</Button>
        {mine.length > 0 && (
          <Button type="button" size="sm" variant="outline" disabled={save.isPending} title="Takes away what people wrote for this column" onClick={() => save.mutate(Object.fromEntries(mine.map((r) => [r, null])))}>
            Go back to the suggested values
          </Button>
        )}
        <Button type="button" size="sm" variant="ghost" onClick={onClose}>Close</Button>
      </div>
    </form>
  );
}

const suggested = (c: GlossaryColumn) =>
  Object.entries(c.rules).some(([rule, r]) => !r.stale && (r.by === "agent" || (r.by === "prism" && !r.checked && !!r.value && (rule === "cde" || rule === "level"))));

function ColumnRow({ domain, data, column: c, open, onOpen, onAccept, busy }: { domain: string; data: GlossaryTable; column: GlossaryColumn; open: boolean; onOpen: () => void; onAccept: () => void; busy: boolean }) {
  const r = c.rules;
  const term = data.terms.find((t) => t.id === r.term.value);
  const sensitive = data.sensitive_labels.includes(r.classification.value ?? "");
  const sql = r.calculation.by === "prism" && !r.calculation.checked;
  return (
    <Fragment>
      <TableRow className="[&>td]:align-top">
        <TableCell className="min-w-40 max-w-64">
          <Mono className="break-words font-medium">{c.name}</Mono>
          {c.key && <KeyRound className="ml-1 inline size-3 text-muted-foreground" aria-label="Key" />}
          <div className="text-xs text-muted-foreground">{[c.type, c.kind === "worked_out" ? "worked out" : null].filter(Boolean).join(", ")}</div>
          {c.unknown && <div className="text-xs text-warning">{c.unknown}</div>}
          {c.to_check.length > 0 && <ul className="mt-1.5 space-y-0.5 text-[11px] text-warning">{c.to_check.map((x) => <li key={x.message}>{x.message}</li>)}</ul>}
        </TableCell>
        <TableCell className="min-w-40 max-w-96 text-sm">{r.description.value ?? <Unknown />}<Origin domain={domain} rule={r.description} /></TableCell>
        <TableCell className="max-w-40">
          {r.classification.value ? <Badge tone={sensitive ? "warn" : "outline"}>{r.classification.value}</Badge> : <Unknown />}
          {sensitive && <Origin domain={domain} rule={r.classification} />}
        </TableCell>
        <TableCell className="max-w-48 text-sm">
          {r.cde.value ? <><Badge tone="info">CDE</Badge> {r.level.value ? <span className="text-xs">{r.level.value}</span> : <Unknown />}<Origin domain={domain} rule={r.cde} /></> : <span className="text-muted-foreground">No</span>}
        </TableCell>
        <TableCell className="max-w-48 text-sm">
          {term ? <><a href={href.terms(domain, term.id)}>{term.name}</a><Origin domain={domain} rule={r.term} /></> : r.cde.value && data.in_sheet ? <Unknown /> : <span className="text-muted-foreground">None</span>}
        </TableCell>
        {data.table.kind === "model" && (
          <TableCell className="min-w-40 max-w-80 text-sm">
            <div className={cn("[overflow-wrap:anywhere]", sql && "line-clamp-4 font-mono text-[11px]")} title={sql ? r.calculation.value ?? undefined : undefined}>{r.calculation.value}</div>
            {r.calculation.by !== "prism" && <Origin domain={domain} rule={r.calculation} />}
          </TableCell>
        )}
        <TableCell>
          <div className="flex flex-col items-end gap-1">
            {suggested(c) && <Button size="sm" variant="outline" disabled={busy} onClick={onAccept} aria-label={`Accept ${c.name}`}><Check /> Accept</Button>}
            <Button size="sm" variant="ghost" onClick={onOpen} aria-expanded={open} aria-label={`Edit ${c.name}`}><Pencil /></Button>
          </div>
        </TableCell>
      </TableRow>
      {open && <TableRow className="hover:bg-transparent"><TableCell colSpan={7} className="p-0"><ColumnEditor domain={domain} data={data} column={c} onClose={onOpen} /></TableCell></TableRow>}
    </Fragment>
  );
}

// One table ------------------------------------------------------------------------------------------------------

function Details({ domain, data }: { domain: string; data: GlossaryTable }) {
  const [start, setStart] = useState<GlossaryDetails>(data.details);
  const [form, setForm] = useState(start);
  const done = useGlossarySave(domain, data.table.id);
  const save = useMutation({ mutationFn: () => api.saveGlossaryTable(domain, data.table.id, changed), onSuccess: (saved) => { done(saved); setStart(saved.details); setForm(saved.details); } });
  const keys = Object.keys(DETAIL_LABEL) as (keyof GlossaryDetails)[];
  const changed = Object.fromEntries(keys.filter((k) => (form[k] ?? "") !== (start[k] ?? "")).map((k) => [k, form[k]]));
  return (
    <Card className="p-4">
      <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }} className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          {keys.map((k) => (
            <Field key={k} label={DETAIL_LABEL[k]}>
              <Input value={form[k] ?? ""} onChange={(e) => setForm({ ...form, [k]: e.target.value })} placeholder={k === "master_layer" ? "For example Enterprise master" : TO_CONFIRM} />
            </Field>
          ))}
        </div>
        <ErrorState error={save.error} />
        {Object.keys(changed).length > 0 && <Button type="submit" size="sm" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save details"}</Button>}
      </form>
    </Card>
  );
}

function TableView({ domain, table }: { domain: string; table: string }) {
  const q = useQuery({ queryKey: ["domain", domain, "glossary", "table", table], queryFn: () => api.glossaryTable(domain, table) });
  const [open, setOpen] = useState<string | null>(null);
  const [only, setOnly] = useState(false);
  const done = useGlossarySave(domain, table);
  const draft = useMutation({ mutationFn: () => api.draftGlossary(domain, table), onSuccess: done });
  const accept = useMutation({ mutationFn: (columns?: string[]) => api.acceptGlossary(domain, table, columns), onSuccess: done });
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <PageSkeleton />;
  const { table: t, columns } = q.data;
  const own = columns.filter((c) => !c.system);
  const toCheck = own.filter((c) => c.to_check.length > 0);
  const drafts = own.filter(suggested);
  const drafted = draft.data?.drafted;
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="ghost" size="sm" asChild><a href={href.glossary(domain)} className="hover:no-underline"><ArrowLeft /> All tables</a></Button>
        <h2 className="min-w-0 break-words font-mono text-lg font-semibold">{t.name}</h2>
        <Badge tone="outline">{LAYER_LABEL[t.layer]}</Badge>
        <a href={href.lineage(domain, t.id)} className="text-sm">Lineage</a>
        <div className="ml-auto flex flex-wrap gap-2">
          <Button onClick={() => draft.mutate()} disabled={draft.isPending}><Sparkles /> {draft.isPending ? "Drafting…" : "Draft with the agent"}</Button>
          {drafts.length > 0 && <Button variant="outline" onClick={() => accept.mutate(undefined)} disabled={accept.isPending}><Check /> Accept all ({drafts.length})</Button>}
          {q.data.in_sheet && <Button variant="outline" asChild><a href={api.glossaryExportUrl(domain, t.id)} download className="hover:no-underline"><Download /> Excel sheet</a></Button>}
        </div>
      </div>
      <ErrorState error={draft.error ?? accept.error} />
      {drafted && (
        <Callout tone={drafted.notice && drafted.drafter !== null ? "warn" : "info"} icon={<Sparkles />} title={drafted.columns.length ? `Drafts are ready for ${drafted.columns.length} column${drafted.columns.length === 1 ? "" : "s"}` : "No new drafts"}>
          {drafted.notice ?? "Read each one. Then press Accept, or correct it with the pencil."}
        </Callout>
      )}
      {t.problem && <Callout tone="warn" icon={<AlertTriangle />} title="PRISM cannot follow the SQL of this model">Its columns inherit nothing. Fill them by hand.</Callout>}
      {q.data.in_sheet && <Details key={table} domain={domain} data={q.data} />}
      {toCheck.length > 0 && (
        <label className="flex w-fit cursor-pointer items-center gap-2 text-sm"><Checkbox checked={only} onChange={(e) => setOnly(e.target.checked)} /> Show only what is still to check ({toCheck.length} of {own.length})</label>
      )}
      <Card className="overflow-x-auto p-0">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Column</TableHead><TableHead>Description</TableHead><TableHead>Classification</TableHead><TableHead>CDE and level</TableHead>
              <TableHead>Business term</TableHead>{t.kind === "model" && <TableHead>Calculation</TableHead>}<TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {(only ? toCheck : own).map((c) => (
              <ColumnRow key={c.name} domain={domain} data={q.data} column={c} open={open === c.name} busy={accept.isPending}
                onOpen={() => setOpen(open === c.name ? null : c.name)} onAccept={() => accept.mutate([c.name])} />
            ))}
          </TableBody>
        </Table>
      </Card>
      <p className="text-xs text-muted-foreground">Rules set on a datalake column pass to every model that copies it. A worked out column takes the highest classification of its inputs, and needs its own description. Columns that PRISM adds are left out here.</p>
    </>
  );
}

// All tables, and all terms -----------------------------------------------------------------------------------------

function Tables({ domain, data }: { domain: string; data: GlossaryOverview }) {
  const [text, setText] = useState("");
  const [layer, setLayer] = useState("");
  const layers = [...new Set(data.tables.map((t) => t.layer))];
  const shown = data.tables.filter((t) => t.name.includes(text.trim().toLowerCase()) && (!layer || t.layer === layer));
  if (!data.tables.length) return <EmptyState title="No published tables yet" icon={<BookA />}>Publish an object or a model, and its columns appear here.</EmptyState>;
  return (
    <>
      <div className="flex flex-wrap gap-3">
        <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Find a table" aria-label="Find a table" className="max-w-md" />
        <NativeSelect value={layer} onChange={(e) => setLayer(e.target.value)} aria-label="Layer" className="w-40">
          <option value="">All layers</option>
          {layers.map((l) => <option key={l} value={l}>{LAYER_LABEL[l]}</option>)}
        </NativeSelect>
      </div>
      <Card className="overflow-x-auto p-0" data-tour="glossary">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent"><TableHead>Table</TableHead><TableHead>Layer</TableHead><TableHead>Columns with a description</TableHead><TableHead>CDEs</TableHead><TableHead>Columns to check</TableHead></TableRow>
          </TableHeader>
          <TableBody>
            {shown.map((t) => (
              <TableRow key={t.id}>
                <TableCell><a href={href.glossary(domain, t.id)} className="font-mono text-[13px] font-medium">{t.name}</a>{t.status === "draft" && <Badge tone="warn" className="ml-2">Draft</Badge>}</TableCell>
                <TableCell><Badge tone="outline">{LAYER_LABEL[t.layer]}</Badge></TableCell>
                <TableCell className="tabular-nums">{t.described} of {t.columns}</TableCell>
                <TableCell className="tabular-nums">{t.cdes || <span className="text-muted-foreground">0</span>}</TableCell>
                <TableCell className="tabular-nums">{t.to_check ? <Badge tone="warn">{t.to_check}</Badge> : <Badge tone="good">All done</Badge>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
    </>
  );
}

const STATUS_TONE = { draft: "warn", checked: "good", in_catalogue: "info", retired: "muted" } as const;

function Terms({ domain, data, start }: { domain: string; data: GlossaryOverview; start: string | null }) {
  const client = useQueryClient();
  const [open, setOpen] = useState<string | null>(start);
  const [text, setText] = useState("");
  const refresh = () => client.invalidateQueries({ queryKey: ["domain", domain, "glossary"] });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteTerm(domain, id), onSuccess: refresh });
  const saved = () => { setOpen(null); void refresh(); };
  const q = text.trim().toLowerCase();
  const shown = data.terms.filter((t) => [t.name, t.definition ?? "", ...t.synonyms].some((x) => x.toLowerCase().includes(q)));
  const row = (t: GlossaryTerm) => (
    <Fragment key={t.id}>
      <TableRow className="[&>td]:align-top">
        <TableCell className="max-w-64"><div className="font-medium">{t.name}</div>{t.synonyms.length > 0 && <div className="text-xs text-muted-foreground">Also: {t.synonyms.join(", ")}</div>}{t.problems.map((p) => <div key={p.rule} className="text-xs text-warning">{p.message}</div>)}</TableCell>
        <TableCell className="min-w-64 max-w-xl text-sm">{t.definition ?? <Unknown />}{t.by === "agent" && t.reason && <div className="mt-0.5 text-[11px] text-muted-foreground">Agent: {t.reason}</div>}</TableCell>
        <TableCell><Badge tone={STATUS_TONE[t.status]}>{STATUS_LABEL[t.status]}</Badge></TableCell>
        <TableCell className="max-w-72">{t.used_by.length === 0 ? <span className="text-xs text-muted-foreground">No column yet</span> : t.used_by.map((u) => <a key={`${u.table}.${u.column}`} href={href.glossary(domain, u.table)} className="block truncate font-mono text-xs">{u.name}.{u.column}</a>)}</TableCell>
        <TableCell className="text-right whitespace-nowrap">
          <Button size="sm" variant="ghost" onClick={() => setOpen(open === t.id ? null : t.id)} aria-label={`Edit ${t.name}`}><Pencil /></Button>
          {t.status === "draft" && !t.was_in_catalogue && <Button size="sm" variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate(t.id)} aria-label={`Delete ${t.name}`} title="Delete this draft"><Trash2 /></Button>}
        </TableCell>
      </TableRow>
      {open === t.id && <TableRow className="hover:bg-transparent"><TableCell colSpan={5} className="bg-muted/40 p-0"><TermForm domain={domain} term={t} labels={data.labels} onSaved={saved} onCancel={() => setOpen(null)} /></TableCell></TableRow>}
    </Fragment>
  );
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Find a term" aria-label="Find a term" className="max-w-md" />
        <Button variant="outline" onClick={() => setOpen("new")}><Plus /> Add a term</Button>
      </div>
      <ErrorState error={remove.error} />
      {open === "new" && <Card className="p-0"><TermForm domain={domain} labels={data.labels} onSaved={saved} onCancel={() => setOpen(null)} /></Card>}
      {data.terms.length === 0 ? (
        open !== "new" && <EmptyState title="No terms yet" icon={<BookA />}>Open a master or mart and press Draft with the agent, or add a term yourself.</EmptyState>
      ) : (
        <Card className="overflow-x-auto p-0">
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Term</TableHead><TableHead>Definition</TableHead><TableHead>State</TableHead><TableHead>Used by</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>{shown.map(row)}</TableBody>
          </Table>
        </Card>
      )}
    </>
  );
}

export function GlossaryPage({ domain, table, terms, term }: { domain: string; table: string | null; terms: boolean; term: string | null }) {
  const q = useQuery({ queryKey: ["domain", domain, "glossary"], queryFn: () => api.glossary(domain) });
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <PageSkeleton />;
  const tab = (to: string, label: string, active: boolean) => (
    <a href={to} aria-current={active ? "page" : undefined} className={cn("-mb-px border-b-2 px-3 py-2.5 text-sm font-medium hover:no-underline", active ? "border-primary text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>{label}</a>
  );
  const sheet = q.data.tables.some((t) => t.layer === "master" || t.layer === "mart");
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Run and check"
        title="Glossary"
        description="What each column means, how sensitive it is, and which ones are critical data elements (CDEs). The agent drafts, people correct, and the Excel sheet goes to data governance. Collibra holds the approved terms."
        actions={sheet && <Button variant="outline" asChild><a href={api.glossaryExportUrl(domain)} download className="hover:no-underline"><Download /> Excel sheet for Collibra</a></Button>}
      />
      <nav className="flex gap-1 border-b" aria-label="Glossary">
        {tab(href.glossary(domain), "Tables", !terms)}
        {tab(href.terms(domain), `Terms (${q.data.terms.length})`, terms)}
      </nav>
      {terms ? <Terms key={term ?? ""} domain={domain} data={q.data} start={term} /> : table ? <TableView key={table} domain={domain} table={table} /> : <Tables domain={domain} data={q.data} />}
    </div>
  );
}
