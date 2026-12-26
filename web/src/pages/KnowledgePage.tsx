// Knowledge notes (D221): short notes on how the business and a source system work. A person approves each one,
// and Ask PRISM uses only approved notes.
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, Check, ExternalLink, Lightbulb, Pencil, Plus, Save, Trash2 } from "lucide-react";
import { api, type KnowledgeOverview, type Note, type NoteKind, type NoteRow, type NoteValues, type NoteView } from "@/api";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { href } from "@/router";

const ALL_KEY = ["knowledge", "all"];
const SEARCH_KEY = ["knowledge", "search"];
const noteKey = (id: string) => ["knowledge", "note", id];

export const KIND_LABELS: Record<NoteKind, string> = {
  industry: "Industry", company: "Company", learned: "Learned in PRISM", technology: "Technology",
};
const KIND_HELP: Record<NoteKind, string> = {
  industry: "How insurance, payments or travel works everywhere.",
  company: "How this company works, and its own rules.",
  learned: "A choice that people made in an approved spec, model or request.",
  technology: "A new feature, an end date or a price change of a tool we use.",
};

export function KnowledgePage({ note, fresh }: { note: string | null; fresh: boolean }) {
  if (fresh) return <NewNote />;
  return note ? <OneNote id={note} /> : <AllNotes />;
}

/** Names typed with commas between them, as a list. */
export const namesOf = (text: string): string[] => text.split(",").map((t) => t.trim()).filter(Boolean);

function StateBadge({ row }: { row: Pick<NoteRow, "status" | "check_again"> & { change_waiting?: boolean } }) {
  return (
    <span className="inline-flex flex-wrap gap-1">
      {row.status === "approved" ? <Badge tone="good">Approved</Badge> : row.status === "draft" ? <Badge tone="warn">Draft</Badge> : <Badge tone="muted">Retired</Badge>}
      {row.change_waiting && <Badge tone="warn">A change waits</Badge>}
      {row.check_again && <Badge tone="warn">Check again</Badge>}
    </span>
  );
}

function About({ about }: { about: NoteRow["applies_to"] }) {
  const names = [...about.systems, ...about.objects, ...about.columns];
  if (!names.length) return <span className="text-muted-foreground">Not said</span>;
  return <span className="flex flex-wrap gap-1">{names.map((n) => <Mono key={n} className="text-xs">{n}</Mono>)}</span>;
}

function AllNotes() {
  const client = useQueryClient();
  const all = useQuery({ queryKey: ALL_KEY, queryFn: api.knowledge });
  const [find, setFind] = useState("");
  const [state, setState] = useState("");
  const words = find.trim();
  const inText = useQuery({ queryKey: [...SEARCH_KEY, words], queryFn: () => api.searchKnowledge(words), enabled: words.length > 1, placeholderData: (before) => before });
  const starter = useMutation({ mutationFn: api.addStarterNotes, onSuccess: (data: KnowledgeOverview) => client.setQueryData(ALL_KEY, data) });
  if (all.isLoading) return <PageSkeleton />;
  const data = all.data;
  // PRISM searches the notes. The page only shows what it found, best first.
  const searching = words.length > 1;
  const place = new Map((inText.data ?? []).map((h, i) => [h.id, i]));
  const rows = (data?.notes ?? [])
    .filter((r) => (!state || r.status === state) && (!searching || place.has(r.id)))
    .sort((a, b) => (searching ? place.get(a.id)! - place.get(b.id)! : 0));
  return (
    <div className="space-y-6">
      <PageHeader
        title="Knowledge"
        description="Short notes on how the business and the source systems work. A person approves each note. Ask PRISM answers only from approved notes."
        actions={<Button asChild><a href={href.newNote()}><Plus /> New note</a></Button>}
      />
      <ErrorState error={all.error ?? starter.error} />
      {data && (
        <p className="text-sm text-muted-foreground">
          Approved notes are kept in <Mono className="text-xs">{data.folder.path}</Mono>.{" "}
          {data.folder.kept ? "Reset local data does not remove them." : "Reset local data removes them. To keep them, name a folder under knowledge in config.yaml."}
        </p>
      )}
      {data && data.unreadable.length > 0 && (
        <Callout tone="warn" title="Some files cannot be read as notes">
          {data.unreadable.join(", ")}. A file in the notes folder needs its block of fields at the top, and the block must say approved or retired. PRISM does not use these files.
        </Callout>
      )}
      {data?.starter.filter((s) => s.added < s.notes).map((s) => (
        <Callout
          key={s.area}
          icon={<Lightbulb />}
          title={`Starter notes for ${s.title.toLowerCase()}`}
          action={<Button variant="outline" disabled={starter.isPending} onClick={() => starter.mutate(s.area)}><Plus /> Add the starter notes for {s.title.toLowerCase()}</Button>}
        >
          {s.notes} short notes about a public report format. They come in as drafts. Read each one and approve it, or change it first.
        </Callout>
      ))}
      {data && (data.notes.length ? (
        <>
          <Card className="flex flex-wrap items-end gap-3 p-4">
            <div className="w-80">
              <Label htmlFor="find-note">Search the notes</Label>
              <Input id="find-note" value={find} onChange={(e) => setFind(e.target.value)} placeholder="payout reference" className="mt-1" />
            </div>
            <div>
              <Label htmlFor="note-state">State</Label>
              <NativeSelect id="note-state" value={state} onChange={(e) => setState(e.target.value)} className="mt-1">
                <option value="">All ({data.notes.length})</option>
                <option value="approved">Approved ({data.counts.approved})</option>
                <option value="draft">Draft ({data.counts.draft})</option>
                <option value="retired">Retired ({data.counts.retired})</option>
              </NativeSelect>
            </div>
          </Card>
          {rows.length ? (
            <Card className="overflow-x-auto">
              <Table>
                <TableHeader><TableRow><TableHead>Note</TableHead><TableHead>About</TableHead><TableHead>Source</TableHead><TableHead>State</TableHead><TableHead>Approved by</TableHead></TableRow></TableHeader>
                <TableBody>
                  {rows.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>
                        <a href={href.knowledge(r.id)} className="break-words font-medium">{r.title}</a>
                        <div className="text-xs text-muted-foreground">{KIND_LABELS[r.kind]} · {r.area}</div>
                      </TableCell>
                      <TableCell><About about={r.applies_to} /></TableCell>
                      <TableCell className="max-w-xs break-words">{r.source.title ?? <span className="text-muted-foreground">Not written yet</span>}</TableCell>
                      <TableCell className="max-w-xs break-words">
                        <StateBadge row={r} />
                        {r.status === "retired" && r.retire_reason && <div className="mt-1 text-xs text-muted-foreground">{r.retire_reason}</div>}
                      </TableCell>
                      <TableCell>{r.approved_by ?? ""}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Card>
          ) : <EmptyState icon={<Lightbulb />} title="No note fits">Try other words, or choose All under State.</EmptyState>}
        </>
      ) : <EmptyState icon={<Lightbulb />} title="No note yet">Write the first note with New note, or add the starter notes above.</EmptyState>)}
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <div className="grid grid-cols-[10rem_minmax(0,1fr)] gap-2 text-sm"><span className="text-muted-foreground">{label}</span><span className="min-w-0 break-words">{children}</span></div>;
}

function NoteCard({ note, heading }: { note: Note; heading: string }) {
  return (
    <Card className="space-y-4 p-5" aria-label={heading}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold">{heading}</h2>
        <StateBadge row={note} />
      </div>
      <p className="max-w-3xl whitespace-pre-wrap break-words text-sm leading-6">{note.text}</p>
      <div className="space-y-1.5 border-t pt-4">
        <Field label="Kind">{KIND_LABELS[note.kind]}</Field>
        <Field label="About"><About about={note.applies_to} /></Field>
        {note.terms.length > 0 && <Field label="Glossary terms"><span className="flex flex-wrap gap-1">{note.terms.map((t) => <Mono key={t} className="text-xs">{t}</Mono>)}</span></Field>}
        <Field label="Source">
          {note.source.title ?? "Not written yet"}
          {note.source.link && <a href={note.source.link} target="_blank" rel="noreferrer" className="ml-2 inline-flex items-center gap-1 text-primary">Open <ExternalLink className="size-3" /></a>}
          {note.source.read_on && <span className="text-muted-foreground"> · read on {note.source.read_on}</span>}
        </Field>
        <Field label="Written by">{note.written_by ?? "Not known"}{note.written_at && <span className="text-muted-foreground"> · {formatTime(note.written_at)}</span>}</Field>
        {note.approved_by && <Field label="Approved by">{note.approved_by} <span className="text-muted-foreground">· {note.approved_at?.slice(0, 10)}</span></Field>}
        {note.status === "approved" && note.check_again_after && <Field label="Check again after">{note.check_again_after}</Field>}
        {note.status === "retired" && <Field label="Retired by">{note.retired_by} <span className="text-muted-foreground">· {note.retire_reason}</span></Field>}
      </div>
    </Card>
  );
}

function OneNote({ id }: { id: string }) {
  const client = useQueryClient();
  const one = useQuery({ queryKey: noteKey(id), queryFn: () => api.knowledgeNote(id), retry: false });
  const [editing, setEditing] = useState(false);
  const [reason, setReason] = useState<string | null>(null); // the retire form is open when this is a text
  const took = (next: NoteView) => {
    void client.invalidateQueries({ queryKey: ALL_KEY });
    void client.invalidateQueries({ queryKey: SEARCH_KEY });
    if (!next.note && !next.draft) window.location.hash = href.knowledge();
    else client.setQueryData(noteKey(id), next);
    setEditing(false);
    setReason(null);
  };
  const act = useMutation({ mutationFn: (what: () => Promise<NoteView>) => what(), onSuccess: took });
  if (one.isLoading) return <PageSkeleton />;
  if (!one.data) return <ErrorState error={one.error} />;
  const { note, draft } = one.data;
  const shown = (draft ?? note)!;
  if (editing) return <NoteForm id={id} start={shown} onSaved={took} onCancel={() => setEditing(false)} />;
  const inUse = note?.status === "approved";
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<a href={href.knowledge()}>Knowledge</a>}
        title={shown.title}
        description={<Mono className="text-xs">{id}</Mono>}
        actions={
          <>
            <Button variant="outline" disabled={act.isPending} onClick={() => setEditing(true)}><Pencil /> {draft ? "Change the draft" : "Change this note"}</Button>
            {draft && <Button variant="outline" disabled={act.isPending} onClick={() => act.mutate(() => api.discardKnowledgeDraft(id))}><Trash2 /> Discard the draft</Button>}
            {inUse && !draft && <Button variant="outline" disabled={act.isPending} onClick={() => setReason("")}><Archive /> Retire</Button>}
            {draft && <Button disabled={act.isPending} onClick={() => act.mutate(() => api.approveKnowledgeNote(id, draft.hash))}><Check /> Approve</Button>}
          </>
        }
      />
      <ErrorState error={act.error} />
      {draft && (
        <Callout tone="warn" title={inUse ? "A change to this note waits for approval" : "This note is a draft"}>
          {inUse ? "Ask PRISM still uses the approved text below. " : "Ask PRISM does not use a draft. "}
          Read the draft, and check it against its source. Approve it only when every sentence is right.
        </Callout>
      )}
      {reason !== null && (
        <Card className="p-4">
          <form className="flex flex-wrap items-end gap-3" aria-label="Retire this note" onSubmit={(e) => { e.preventDefault(); act.mutate(() => api.retireKnowledgeNote(id, reason)); }}>
            <div className="min-w-80 flex-1">
              <Label htmlFor="retire-reason">Why is this note retired?</Label>
              <Input id="retire-reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="The report changed in March" className="mt-1" />
            </div>
            <Button type="submit" variant="destructive" disabled={act.isPending || !reason.trim()}><Archive /> Retire the note</Button>
            <Button type="button" variant="ghost" onClick={() => setReason(null)}>Cancel</Button>
            <p className="w-full text-xs text-muted-foreground">A retired note stays here to read. The search and Ask PRISM do not use it.</p>
          </form>
        </Card>
      )}
      {draft && <NoteCard note={draft} heading={note ? "The change that waits" : "Draft"} />}
      {note && <NoteCard note={note} heading={note.status === "retired" ? "Retired note" : "Approved note"} />}
    </div>
  );
}

function NewNote() {
  return <NoteForm id={null} start={null} onSaved={(next) => { window.location.hash = href.knowledge(next.id); }} onCancel={() => { window.location.hash = href.knowledge(); }} />;
}

function NoteForm({ id, start, onSaved, onCancel }: { id: string | null; start: Note | null; onSaved: (next: NoteView) => void; onCancel: () => void }) {
  const client = useQueryClient();
  const all = useQuery({ queryKey: ALL_KEY, queryFn: api.knowledge });
  const [title, setTitle] = useState(start?.title ?? "");
  const [area, setArea] = useState("");
  const [kind, setKind] = useState<NoteKind>(start?.kind ?? "industry");
  const [text, setText] = useState(start?.text ?? "");
  const [systems, setSystems] = useState(start?.applies_to.systems.join(", ") ?? "");
  const [objects, setObjects] = useState(start?.applies_to.objects.join(", ") ?? "");
  const [columns, setColumns] = useState(start?.applies_to.columns.join(", ") ?? "");
  const [terms, setTerms] = useState(start?.terms.join(", ") ?? "");
  const [source, setSource] = useState(start?.source.title ?? "");
  const [link, setLink] = useState(start?.source.link ?? "");
  const [readOn, setReadOn] = useState(start?.source.read_on ?? "");
  const values = (): NoteValues => ({
    title, kind, text, ...(id ? {} : { area: area.trim() }),
    applies_to: { systems: namesOf(systems), objects: namesOf(objects), columns: namesOf(columns) }, terms: namesOf(terms),
    source: { title: source.trim() || null, link: link.trim() || null, read_on: readOn || null },
  });
  const save = useMutation({
    mutationFn: () => api.saveKnowledgeNote(values(), id),
    onSuccess: (next) => { void client.invalidateQueries({ queryKey: ALL_KEY }); onSaved(next); },
  });
  // The limit comes from PRISM. Until it is known the page shows no limit, and PRISM still refuses a note that is too long.
  const most = useQuery({ queryKey: ALL_KEY, queryFn: api.knowledge }).data?.limits.text;
  const tooLong = most !== undefined && text.length > most;
  const ready = title.trim() && text.trim() && !tooLong && (id || area.trim());
  return (
    <form className="space-y-6" aria-label={id ? "Change the note" : "New note"} onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <PageHeader
        eyebrow={<a href={href.knowledge()}>Knowledge</a>}
        title={id ? "Change the note" : "New note"}
        description="Say how one thing works, in a few short sentences. The note is saved as a draft, and a person approves it."
        actions={<><Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button><Button type="submit" disabled={!ready || save.isPending}><Save /> Save as a draft</Button></>}
      />
      <ErrorState error={save.error} />
      <Card className="space-y-4 p-5">
        <div className="max-w-2xl">
          <Label htmlFor="note-title">Title</Label>
          <Input id="note-title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Fee rows have no payment reference" className="mt-1" />
        </div>
        <div className="flex flex-wrap gap-4">
          {!id && (
            <div className="w-60">
              <Label htmlFor="note-area">Area</Label>
              <Input id="note-area" list="note-areas" value={area} onChange={(e) => setArea(e.target.value)} placeholder="payments" className="mt-1" />
              <datalist id="note-areas">{all.data?.areas.map((a) => <option key={a} value={a} />)}</datalist>
              <p className="mt-1 text-xs text-muted-foreground">One short name in small letters. It is the folder of the note.</p>
            </div>
          )}
          <div className="w-72">
            <Label htmlFor="note-kind">Kind</Label>
            <NativeSelect id="note-kind" value={kind} onChange={(e) => setKind(e.target.value as NoteKind)} className="mt-1">
              {(Object.keys(KIND_LABELS) as NoteKind[]).map((k) => <option key={k} value={k}>{KIND_LABELS[k]}</option>)}
            </NativeSelect>
            <p className="mt-1 text-xs text-muted-foreground">{KIND_HELP[kind]}</p>
          </div>
        </div>
        <div className="max-w-3xl">
          <Label htmlFor="note-text">The note</Label>
          <Textarea id="note-text" value={text} onChange={(e) => setText(e.target.value)} rows={8} className="mt-1 block w-full" />
          <p className={`mt-1 text-xs ${tooLong ? "text-danger" : "text-muted-foreground"}`}>
            {text.length.toLocaleString("en-IN")}{most !== undefined && ` of ${most.toLocaleString("en-IN")}`} letters. Say how it works and what to do. Do not write what a term means: that belongs in the Glossary.
          </p>
        </div>
      </Card>
      <Card className="space-y-4 p-5">
        <h2 className="text-sm font-semibold">What the note is about</h2>
        <p className="text-xs text-muted-foreground">PRISM shows the note first when a person works on one of these. Put a comma between names.</p>
        <div className="grid gap-4 md:grid-cols-3">
          <div><Label htmlFor="note-systems">Source systems</Label><Input id="note-systems" value={systems} onChange={(e) => setSystems(e.target.value)} placeholder="adyen" className="mt-1" /></div>
          <div><Label htmlFor="note-objects">Objects</Label><Input id="note-objects" value={objects} onChange={(e) => setObjects(e.target.value)} placeholder="adyen_settlement_detail" className="mt-1" /></div>
          <div><Label htmlFor="note-columns">Columns</Label><Input id="note-columns" value={columns} onChange={(e) => setColumns(e.target.value)} placeholder="psp_reference, journal_type" className="mt-1" /></div>
        </div>
        <div className="max-w-2xl">
          <Label htmlFor="note-terms">Glossary terms</Label>
          <Input id="note-terms" value={terms} onChange={(e) => setTerms(e.target.value)} placeholder="finance_accounting/merchant_number" className="mt-1" />
          <p className="mt-1 text-xs text-muted-foreground">The id of each term the note uses, from the Glossary page.</p>
        </div>
      </Card>
      <Card className="space-y-4 p-5">
        <h2 className="text-sm font-semibold">Where this comes from</h2>
        <p className="text-xs text-muted-foreground">A note cannot be approved without its source. Write the note in your own words, and do not copy the page.</p>
        <div className="grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,2fr)_minmax(0,1fr)]">
          <div><Label htmlFor="note-source">Source</Label><Input id="note-source" value={source} onChange={(e) => setSource(e.target.value)} placeholder="Adyen documentation: Settlement details report" className="mt-1" /></div>
          <div><Label htmlFor="note-link">Link</Label><Input id="note-link" value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://" className="mt-1" /></div>
          <div><Label htmlFor="note-read-on">Read on</Label><Input id="note-read-on" type="date" value={readOn} onChange={(e) => setReadOn(e.target.value)} className="mt-1" /></div>
        </div>
      </Card>
    </form>
  );
}
