// Live marts (D211): make one from a published master or mart, choose how a mart reads a model, and say how new its
// numbers are. Core writes the SQL, the end of day check and every reason; this shows them.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Radio, X } from "lucide-react";
import { useState } from "react";
import { api, type LiveAbout, type LiveMartRun, type ModelSpec, type OutputColumn } from "@/api";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { clockTime } from "@/format";
import { DEFAULT_LOAD, setRead } from "@/pages/modelEdit";
import { href } from "@/router";

const MANY = 10;
const BUSINESS_DATE = "etl_business_date"; // core puts it on every row
const toggled = (list: string[], name: string) => (list.includes(name) ? list.filter((x) => x !== name) : [...list, name]);

export function MakeLiveMart({ domain, model, keyColumns, columns }: { domain: string; model: string; keyColumns: string[]; columns: OutputColumn[] }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)} title="A small mart with a few of these numbers, only minutes old">
        <Radio /> Make a live mart
      </Button>
      {open && <Dialog domain={domain} model={model} keyColumns={keyColumns} columns={columns} onClose={() => setOpen(false)} />}
    </>
  );
}

function Dialog({ domain, model, keyColumns, columns, onClose }: { domain: string; model: string; keyColumns: string[]; columns: OutputColumn[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(`${model}_live`);
  const [key, setKey] = useState(keyColumns);
  const [values, setValues] = useState<string[]>([]);
  const [where, setWhere] = useState("");
  const names = columns.map((c) => c.name);
  const addedUp = !keyColumns.every((k) => key.includes(k));
  const make = useMutation({
    mutationFn: () => api.makeLiveMart(domain, model, { name, key, values, where: where.trim() || null }),
    onSuccess: (made) => {
      void qc.invalidateQueries({ queryKey: ["models", domain] });
      window.location.hash = href.model(domain, made.spec.model);
      onClose();
    },
  });
  const tickKey = (column: string) => {
    setKey(toggled(key, column));
    setValues(values.filter((v) => v !== column));
  };
  return (
    <div className="fixed inset-0 z-50 m-0! flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={`Make a live mart from ${model}`}>
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative flex max-h-[90vh] w-full max-w-3xl flex-col rounded-xl border bg-background shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
          <div className="flex items-center gap-2 text-base font-semibold"><Radio className="size-4 text-primary" /> Make a live mart from <Mono>{model}</Mono></div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close"><X /></Button>
        </div>
        <div className="min-h-0 flex-1 space-y-4 overflow-auto p-5 text-sm">
          <p className="text-muted-foreground">
            A live mart shows a few important numbers soon after each load. It does not wait for <Mono>{model}</Mono> to run. At the
            end of the day, PRISM checks that both have the same numbers.
          </p>
          <div>
            <Label>Name</Label>
            <Input value={name} onChange={(e) => setName(e.target.value)} className="mt-1 font-mono" aria-label="Name of the live mart" />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <Ticks label="One row for each" names={[...keyColumns, ...names.filter((n) => !keyColumns.includes(n))]} ticked={key} onTick={tickKey} />
            <Ticks label="Values" names={names.filter((n) => !key.includes(n) && n !== BUSINESS_DATE)} ticked={values} onTick={(c) => setValues(toggled(values, c))} />
          </div>
          {addedUp && key.length > 0 && (
            <Callout tone="info" icon={<AlertTriangle />} title="The values are added up">
              A key column of {model} is left out ({keyColumns.filter((k) => !key.includes(k)).join(", ")}). So each row is the total of
              many rows. An average or a count of different values cannot be added up.
            </Callout>
          )}
          {values.length > MANY && (
            <Callout tone="warn" icon={<AlertTriangle />} title={`${values.length} values are many for a live mart`}>
              Each run works all of them out again. Keep up to {MANY}, so that a run stays short.
            </Callout>
          )}
          <div>
            <Label>Only these rows</Label>
            <Input value={where} onChange={(e) => setWhere(e.target.value)} className="mt-1 font-mono text-xs" aria-label="Only these rows" placeholder="etl_business_date = :business_date" />
            <p className="mt-1 text-xs text-muted-foreground">A condition in SQL on the columns of {model}. Leave it empty to keep all rows.</p>
          </div>
          <ErrorState error={make.error} stripStatus />
        </div>
        <div className="flex items-center justify-between gap-3 border-t px-5 py-3">
          <span className="text-xs text-muted-foreground">PRISM writes a draft. You check it and publish it.</span>
          <Button onClick={() => make.mutate()} disabled={!name || !key.length || !values.length || make.isPending}>
            {make.isPending ? "Making the draft…" : "Make the draft"}
          </Button>
        </div>
      </div>
    </div>
  );
}

function Ticks({ label, names, ticked, onTick }: { label: string; names: string[]; ticked: string[]; onTick: (name: string) => void }) {
  return (
    <div role="group" aria-label={label}>
      <div className="text-sm font-medium">{label}</div>
      <div className="mt-1 max-h-56 space-y-1 overflow-auto rounded-lg border p-2">
        {names.map((n) => (
          <label key={n} className="flex items-center gap-2">
            <input type="checkbox" checked={ticked.includes(n)} onChange={() => onTick(n)} aria-label={n} /> <Mono className="text-xs">{n}</Mono>
          </label>
        ))}
      </div>
    </div>
  );
}

/** The top of a live mart's page: how new its numbers are, and which model they follow. */
export function LiveBanner({ domain, live, failed, draft, now }: { domain: string; live: LiveAbout; failed?: string; draft?: boolean; now?: Date }) {
  return (
    <Callout tone={failed ? "bad" : live.slow ? "warn" : "info"} icon={<Radio />}
      title={live.data_up_to ? `Live. Data up to ${clockTime(live.data_up_to, now)}` : "Live. It has not run yet"}>
      <div className="space-y-1">
        {failed && <p>The last run failed, so these are older numbers. {failed}</p>}
        {live.slow && <p>{live.slow}</p>}
        <p>
          {live.follows.length > 0
            ? <>It follows {live.follows.map((f, n) => <span key={f.model}>{n > 0 && " and "}<a href={href.model(domain, f.model)}>{f.model}</a></span>)}, and works these numbers out again from the newest rows.</>
            : "It works these numbers out again from the newest rows of its objects."}{" "}
          {live.after_load ? (draft ? "Once published, it runs after each load." : "It runs after each load.") : "It runs when a person or a workflow starts it."}
        </p>
        {live.sources.length > 0 && (
          <ul className="flex flex-wrap gap-x-4 text-xs text-muted-foreground">
            {live.sources.map((s) => <li key={s.ref}><Mono className="text-xs">{s.ref}</Mono>: {s.loaded ? clockTime(s.loaded, now) : "no load yet"}{!!s.waiting && `, with ${s.waiting.toLocaleString()} ${s.waiting === 1 ? "row" : "rows"} from staging`}</li>)}
          </ul>
        )}
        {!!live.datalake_only?.length && (
          <p className="text-xs text-muted-foreground">
            The rows of {live.datalake_only.join(", ")} cannot wait in staging. This mart reads them from the datalake.
          </p>
        )}
      </div>
    </Callout>
  );
}

/** How a mart reads an input: a model from its saved table or live, an object from the datalake or with the rows that wait in
 * staging too. A model that keeps history can be read with its old versions, in any layer (D214). */
export function ReadChoice({ spec, index, setSpec, hasVersions = false }: { spec: ModelSpec; index: number; setSpec: (s: ModelSpec) => void; hasVersions?: boolean }) {
  const input = spec.inputs[index];
  const isModel = input.kind === "model";
  const versions = isModel && (hasVersions || input.read === "history");
  const live = spec.layer === "mart" || input.read === "live";
  if (!live && !versions) return null;
  if (!isModel && !["current", "live"].includes(input.read ?? "current")) return null; // it reads every version
  const inputs = (where: string) => spec.inputs.map((i, n) => (n === index ? { ...i, filter: where || null } : i));
  return (
    <>
    <label className="flex items-center gap-1.5">
      read
      <NativeSelect value={input.read ?? "current"} onChange={(e) => setSpec(setRead(spec, index, e.target.value as "current" | "live" | "history"))} className="h-7 text-xs" aria-label={`How to read ${input.ref}`}>
        <option value="current">{isModel ? "Its saved table" : "The datalake"}</option>
        {live && <option value="live">{isModel ? "Live, from the newest rows" : "Live, with the rows that wait in staging"}</option>}
        {versions && <option value="history">Every version, old ones too</option>}
      </NativeSelect>
    </label>
    {input.read === "live" && (
      <label className="flex items-center gap-1.5">
        only rows where
        <Input value={input.filter ?? ""} onChange={(e) => setSpec({ ...spec, inputs: inputs(e.target.value) })} className="h-7 w-56 font-mono text-xs" aria-label={`Only rows of ${input.ref} where`} placeholder="all rows" />
      </label>
    )}
    </>
  );
}

/** The switch in the load settings of a live mart. */
export function RunAfterLoad({ spec, setSpec }: { spec: ModelSpec; setSpec: (s: ModelSpec) => void }) {
  if (!spec.inputs.some((i) => i.read === "live")) return null;
  return (
    <label className="col-span-full flex items-center gap-2 text-sm">
      <input type="checkbox" checked={!!spec.load?.run_after_load} onChange={(e) => setSpec({ ...spec, load: { ...(spec.load ?? DEFAULT_LOAD), run_after_load: e.target.checked } })} />
      Run after each load of an object behind it
    </label>
  );
}

/** The live marts that ran after a load. */
export function LiveMartRuns({ domain, runs }: { domain: string; runs: LiveMartRun[] }) {
  return (
    <ul className="space-y-1" aria-label="Live marts that ran after this load">
      {runs.map((r) => (
        <li key={r.model} className="flex flex-wrap items-center gap-2">
          <Badge tone={r.status === "failed" ? "bad" : "good"}>{r.status === "failed" ? "Live mart failed" : "Live mart ran"}</Badge>
          <a href={href.model(domain, r.model)}>{r.model}</a>
          {r.status === "failed" && <span className="text-muted-foreground">{r.message}</span>}
        </li>
      ))}
    </ul>
  );
}
