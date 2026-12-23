// Add or change one business term (D195). Core checks the name against the naming rules while the person types.
import { useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, Check } from "lucide-react";
import { api, type GlossaryTerm, type TermStatus, type TermValues } from "@/api";
import { ErrorState } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input, NativeSelect, Textarea } from "@/components/ui/input";

export const STATUS_LABEL: Record<TermStatus, string> = {
  draft: "Draft",
  checked: "Checked",
  in_catalogue: "In Collibra",
  retired: "Retired",
};

export function Field({ label, note, children, wide }: { label: string; note?: ReactNode; children: ReactNode; wide?: boolean }) {
  return (
    <div className={wide ? "space-y-1 md:col-span-2" : "space-y-1"}>
      <label className="block space-y-1">
        <span className="text-xs font-medium text-muted-foreground">{label}</span>
        {children}
      </label>
      {note && <div className="text-xs text-muted-foreground">{note}</div>}
    </div>
  );
}

function useLater(value: string, ms = 300): string {
  const [later, setLater] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setLater(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return later;
}

const list = (text: string) => text.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);

export function TermForm({ domain, term, labels, start = "", onSaved, onCancel }: { domain: string; term?: GlossaryTerm; labels: string[]; start?: string; onSaved: (term: GlossaryTerm) => void; onCancel: () => void }) {
  const [form, setForm] = useState({
    name: term?.name ?? start, definition: term?.definition ?? "", example: term?.example ?? "", synonyms: (term?.synonyms ?? []).join(", "),
    owner: term?.owner ?? "", steward: term?.steward ?? "", classification: term?.classification ?? "", taxonomy: term?.taxonomy ?? "",
    links: (term?.links ?? []).join("\n"),
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const locked = term?.status === "in_catalogue";
  const asked = useLater(form.name);
  const name = useQuery({
    queryKey: ["domain", domain, "glossary", "name", asked, term?.id], enabled: !!asked.trim() && !locked,
    queryFn: () => api.checkTermName(domain, asked, term?.id),
  });
  const save = useMutation({
    mutationFn: (status?: TermStatus) => {
      const values: TermValues = locked
        ? { status }
        : { ...form, synonyms: list(form.synonyms), links: form.links.split("\n").map((x) => x.trim()).filter(Boolean), classification: form.classification || null, ...(status ? { status } : {}) };
      return api.saveTerm(domain, values, term?.id);
    },
    onSuccess: onSaved,
  });
  const found = name.data?.name === form.name ? name.data : null;
  return (
    <form className="space-y-4 p-4" onSubmit={(e) => { e.preventDefault(); if (!locked) save.mutate(undefined); }}>
      {locked && <p className="text-sm">Collibra has the approved copy of this term, so it is locked here. To prepare a change, set it back to draft. Then ask data governance to change it in Collibra.</p>}
      <fieldset disabled={locked} className="grid gap-3 md:grid-cols-2">
        <Field label="Name" wide>
          <Input value={form.name} onChange={set("name")} aria-invalid={!!found?.problems.length} placeholder="Merchant Net Payment Amount" />
        </Field>
        {found && (
          <div className="text-xs md:col-span-2" role="status">
            {found.problems.length === 0 && <span className="inline-flex items-center gap-1 text-success"><Check className="size-3.5" /> The name follows the rules.</span>}
            {found.problems.map((p) => <div key={p.rule} className="flex items-start gap-1 text-warning"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> {p.message}</div>)}
            {found.better && <button type="button" onClick={() => setForm({ ...form, name: found.better! })} className="mt-1 cursor-pointer text-primary hover:underline">Use “{found.better}”</button>}
          </div>
        )}
        <Field label="Definition" wide note="One or two sentences in business words. Do not repeat the name."><Textarea value={form.definition} onChange={set("definition")} /></Field>
        <Field label="Example" note="Use made-up values only."><Textarea value={form.example} onChange={set("example")} /></Field>
        <Field label="Synonyms" note="Other names for the same thing, with a comma between them."><Textarea value={form.synonyms} onChange={set("synonyms")} /></Field>
        <Field label="Owner"><Input value={form.owner} onChange={set("owner")} placeholder="To Be Confirmed" /></Field>
        <Field label="Steward"><Input value={form.steward} onChange={set("steward")} placeholder="To Be Confirmed" /></Field>
        <Field label="Classification">
          <NativeSelect value={form.classification} onChange={set("classification")}>
            <option value="">{term?.highest ? `Highest of its columns (${term.highest})` : "Highest of its columns"}</option>
            {labels.map((l) => <option key={l}>{l}</option>)}
          </NativeSelect>
        </Field>
        <Field label="Taxonomy" note="Domain, subject area and category."><Input value={form.taxonomy} onChange={set("taxonomy")} placeholder="To Be Confirmed" /></Field>
        <Field label="Links" wide note="One on each line."><Textarea value={form.links} onChange={set("links")} /></Field>
      </fieldset>
      <ErrorState error={save.error} />
      <div className="flex flex-wrap gap-2">
        {!locked && <Button type="submit" disabled={save.isPending || !form.name.trim()}>{save.isPending ? "Saving…" : "Save term"}</Button>}
        {!locked && term?.status === "checked" && <Button type="button" variant="outline" disabled={save.isPending} onClick={() => save.mutate("in_catalogue")}>It is in Collibra now</Button>}
        {locked && <Button type="button" variant="outline" disabled={save.isPending} onClick={() => save.mutate("draft")}>Set back to draft</Button>}
        {term?.status === "retired" && <Button type="button" variant="outline" disabled={save.isPending} onClick={() => save.mutate("draft")}>Bring it back</Button>}
        {term && term.status !== "retired" && term.status !== "draft" && <Button type="button" variant="outline" disabled={save.isPending} onClick={() => save.mutate("retired")}>Retire</Button>}
        <Button type="button" variant="ghost" onClick={onCancel}>Close</Button>
      </div>
    </form>
  );
}
