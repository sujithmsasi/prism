// The surrogate key of a model, and its links to rows of other models (D216).
import { useQuery } from "@tanstack/react-query";
import { KeyRound, Trash2 } from "lucide-react";
import { api, type ModelLink, type ModelSpec, type OutputColumn } from "@/api";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Checkbox, Input, Label, NativeSelect } from "@/components/ui/input";
import { addLink, keepsHistory, setLink } from "@/pages/modelEdit";

export function KeysAndLinks({ domain, spec, setSpec, columns }: {
  domain: string;
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  columns: OutputColumn[];
}) {
  const links = spec.links ?? [];
  // The columns that PRISM adds are no columns to look for another row with
  const added = [spec.surrogate_key, ...links.flatMap((k) => [k.column, `${k.column}_version`])];
  const own = columns.filter((c) => !added.includes(c.name));
  const options = useQuery({
    queryKey: ["models", domain, "link-options", spec.model, own.map((c) => [c.name, c.type])],
    queryFn: () => api.linkOptions(domain, { ...spec, columns: own }),
    enabled: spec.key.length > 0,
    retry: false,
  });
  const models = options.data?.models ?? [];
  const times = own.filter((c) => /^(date|timestamp)/.test(c.type)).map((c) => c.name);
  const key = spec.surrogate_key;
  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div>
        <label className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium">
          <Checkbox checked={key != null} onChange={(e) => setSpec(e.target.checked
            ? { ...spec, surrogate_key: options.data?.surrogate_key ?? `${spec.model}_sk` }
            : { ...spec, surrogate_key: null, surrogate_key_type: "number" })} />
          Surrogate key
        </label>
        <p className="text-xs text-muted-foreground">
          One number for each row, made from the key ({spec.key.join(", ") || "not chosen yet"}). The same key always gets the same number. Other models can link to it.
        </p>
      </div>
      {key != null && (
        <div className="grid gap-3 md:grid-cols-2">
          <div>
            <Label>Name of the surrogate key</Label>
            <Input value={key} onChange={(e) => setSpec({ ...spec, surrogate_key: e.target.value })} className="mt-1 font-mono" aria-label="Name of the surrogate key" />
            {keepsHistory(spec) && <p className="mt-1 text-xs text-muted-foreground">Each version of a row also gets its own number, in <Mono className="text-xs">{key}_version</Mono>.</p>}
          </div>
          <div>
            <Label>Type</Label>
            <NativeSelect value={spec.surrogate_key_type ?? "number"} onChange={(e) => setSpec({ ...spec, surrogate_key_type: e.target.value as "number" | "text" })} className="mt-1" aria-label="Type of the surrogate key">
              <option value="number">Number</option>
              <option value="text">Text of 64 characters</option>
            </NativeSelect>
            <p className="mt-1 text-xs text-muted-foreground">Joins by a number are faster. Choose text only for a table with more than 10 crore rows.</p>
          </div>
        </div>
      )}
      <div className="space-y-3 border-t pt-4">
        <div>
          <div className="text-sm font-medium">Links to other models ({links.length})</div>
          <p className="text-xs text-muted-foreground">A link adds the surrogate key of a row in another model. The two tables can then be joined by this one column.</p>
        </div>
        {links.map((link, i) => <LinkForm key={i} link={link} to={models.find((m) => m.model === link.model)} known={options.isSuccess} columns={own.map((c) => c.name)} times={times}
          onChange={(change) => setSpec(setLink(spec, i, change))} onRemove={() => setSpec({ ...spec, links: links.filter((_, n) => n !== i) })} />)}
        <ErrorState error={options.error} />
        {options.isSuccess && (models.length ? (
          <NativeSelect value="" onChange={(e) => setSpec(addLink(spec, models.find((m) => m.model === e.target.value)!))} className="w-96" aria-label="Add a link">
            <option value="">+ Add a link…</option>
            {models.map((m) => <option key={m.model} value={m.model} disabled={!m.surrogate_key}>{m.model} ({m.layer}){m.surrogate_key ? "" : ": has no surrogate key yet"}</option>)}
          </NativeSelect>
        ) : <p className="text-xs text-muted-foreground">There is no other base or master model in this domain yet.</p>)}
      </div>
    </div>
  );
}

function LinkForm({ link, to, known, columns, times, onChange, onRemove }: {
  link: ModelLink;
  to?: { surrogate_key: string | null; keeps_history: boolean; fits: Record<string, string[]> };
  known: boolean;
  columns: string[];
  times: string[];
  onChange: (change: Partial<ModelLink>) => void;
  onRemove: () => void;
}) {
  return (
    <div className="space-y-3 rounded-lg border bg-card p-3" role="group" aria-label={`Link to ${link.model}`}>
      <div className="flex items-center gap-2 text-sm">
        <KeyRound className="size-4 text-muted-foreground" />
        <Mono className="font-medium">{link.model}</Mono>
        <Button size="icon" variant="ghost" className="ml-auto" onClick={onRemove} aria-label={`Remove the link to ${link.model}`}><Trash2 /></Button>
      </div>
      {known && !to?.surrogate_key && (
        <Callout tone="warn" icon={<KeyRound />} title={to ? `${link.model} has no surrogate key` : `This domain has no model ${link.model}`}>
          {to ? "Give it a surrogate key on its own page, and publish it. Or remove this link." : "Remove this link."}
        </Callout>
      )}
      <div className="grid gap-3 md:grid-cols-2">
        <div className="space-y-2">
          <Label>Find the row where</Label>
          {Object.entries(link.on).map(([there, here]) => {
            const choices = to?.fits[there] ?? columns;
            return (
              <div key={there} className="flex items-center gap-2">
                <Mono className="text-xs">{there}</Mono>
                <span className="text-sm">=</span>
                <NativeSelect value={here} onChange={(e) => onChange({ on: { ...link.on, [there]: e.target.value } })} className="h-8 flex-1 font-mono text-xs" aria-label={`Column for ${there}`}>
                  <option value="">Choose a column</option>
                  {[...choices, ...(here && !choices.includes(here) ? [here] : [])].map((c) => <option key={c} value={c}>{c}</option>)}
                </NativeSelect>
              </div>
            );
          })}
        </div>
        <div>
          <Label>Name of the new column</Label>
          <Input value={link.column} onChange={(e) => onChange({ column: e.target.value })} className="mt-1 font-mono" aria-label="Name of the new column" />
        </div>
        {(to?.keeps_history || link.as_of) && (
          <div>
            <Label>Which version</Label>
            <NativeSelect value={link.as_of ?? ""} onChange={(e) => onChange({ as_of: e.target.value || null })} className="mt-1" aria-label="Which version">
              <option value="">No version, only the row</option>
              {[...new Set([...times, ...(link.as_of ? [link.as_of] : [])])].map((t) => <option key={t} value={t}>The version at {t}</option>)}
            </NativeSelect>
            <p className="mt-1 text-xs text-muted-foreground">
              {link.as_of ? <>The number of the version goes into <Mono className="text-xs">{link.column}_version</Mono>. A time before the first version gets the first one.</>
                : `${link.model} keeps history. With a time, a report can show the row as it was then.`}
            </p>
          </div>
        )}
        <div>
          <Label>When a row has no match</Label>
          <NativeSelect value={link.no_match ?? "warn"} onChange={(e) => onChange({ no_match: e.target.value as "warn" | "fail" })} className="mt-1" aria-label="When a row has no match">
            <option value="warn">Give a warning</option>
            <option value="fail">Stop the run</option>
          </NativeSelect>
        </div>
      </div>
    </div>
  );
}
