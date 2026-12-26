// History in base and master tables (D214): the type of a master, what starts a version, and the versions of one row.
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CalendarClock, History } from "lucide-react";
import { api, type DataPreview, type ModelSpec, type OutputColumn } from "@/api";
import { DataTable } from "@/components/DataTable";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Checkbox, Label, NativeSelect } from "@/components/ui/input";
import { keepsHistory, setHistory, setMasterType, setVersions } from "@/pages/modelEdit";

const TYPES = {
  gold: { label: "Gold master", about: "The one agreed row for each customer, merchant or product. Only the latest row is kept." },
  transaction: { label: "Transaction master", about: "Events such as payments. Old versions are always kept." },
  component: { label: "Component master", about: "A part that other masters are built from. You choose if old versions are kept." },
};

export function MasterTypeField({ spec, setSpec, kept = false }: { spec: ModelSpec; setSpec: (s: ModelSpec) => void; kept?: boolean }) {
  if (spec.layer !== "master") return null;
  const type = spec.master_type ?? "";
  return (
    <div className="max-w-xl">
      <Label>Type of master</Label>
      <NativeSelect value={type} onChange={(e) => setSpec(setMasterType(spec, (e.target.value || null) as ModelSpec["master_type"], kept))} className="mt-1 w-64" aria-label="Type of master">
        <option value="">Not chosen yet</option>
        {Object.entries(TYPES).map(([v, t]) => <option key={v} value={v}>{t.label}</option>)}
      </NativeSelect>
      <p className="mt-1 text-xs text-muted-foreground">
        {type ? TYPES[type].about : "The type decides if old versions of a row are kept. Without a type, only the latest rows are kept."}
      </p>
    </div>
  );
}

/** Keep history, in the review of a base or a master. A gold master and a mart have no such choice. `leftOut`: for a model that was never published,
 *  the columns PRISM left out by itself. A new base table starts with history before it has columns. */
export function KeepHistory({ domain, spec, setSpec, columns, leftOut }: {
  domain: string;
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  columns: OutputColumn[];
  leftOut?: { current: Set<string> };
}) {
  const hidden = spec.layer === "mart" || (spec.layer === "master" && (!spec.master_type || spec.master_type === "gold"));
  const on = keepsHistory(spec);
  const about = useQuery({
    queryKey: ["models", domain, "keep-history", spec.model, JSON.stringify([spec.inputs, spec.build, spec.key, spec.params])],
    queryFn: () => api.keepHistory(domain, { ...spec, history: "scd1", versions: null, master_type: null, load: null, day_check: null }),
    enabled: !hidden && spec.inputs.length > 0 && spec.key.length > 0,
    retry: false,
  });
  const versions = spec.versions ?? {};
  const left = versions.not_for ?? [];
  const daily = (about.data?.not_for ?? []).filter((c) => !left.includes(c));
  const maybe = (about.data?.maybe ?? []).filter((c) => !left.includes(c));
  useEffect(() => {
    const now = leftOut ? daily.filter((c) => !leftOut.current.has(c)) : []; // once, so a person can put it back
    if (hidden || !on || !now.length) return;
    now.forEach((c) => leftOut?.current.add(c));
    setSpec(setVersions(spec, { not_for: [...left, ...now] }));
  });
  if (hidden) return null;
  const always = spec.master_type === "transaction";
  const choices = columns.filter((c) => !spec.key.includes(c.name) && c.name !== spec.surrogate_key);
  const times = choices.filter((c) => /^(date|timestamp)/.test(c.type));
  const toggle = (name: string, leave: boolean) => setSpec(setVersions(spec, { not_for: leave ? [...left, name] : left.filter((c) => c !== name) }));
  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div>
        <label className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium">
          <Checkbox checked={on} disabled={always} onChange={(e) => setSpec(setHistory(spec, e.target.checked, about.data?.not_for))} />
          Keep history
        </label>
        <p className="text-xs text-muted-foreground">
          {always ? "A transaction master always keeps history. " : ""}
          {spec.layer === "base" ? "This is the standard for a base table. " : ""}
          When a row changes, its old version stays in the table with its start and end time. Models that read this table still get only the latest rows.
        </p>
      </div>
      {on && (
        <>
          {daily.length > 0 && (
            <Callout tone="warn" icon={<CalendarClock />} title={`${daily.join(", ")} ${daily.length === 1 ? "has" : "have"} another value in each run`}
              action={<Button size="sm" variant="outline" onClick={() => setSpec(setVersions(spec, { not_for: [...left, ...daily] }))}>Leave {daily.length === 1 ? "it" : "them"} out</Button>}>
              Every row would then get a new version on each day, and the table would grow by all its rows. Leave {daily.length === 1 ? "it" : "them"} out, so that a change there starts no version.
            </Callout>
          )}
          {maybe.length > 0 && (
            <p className="text-xs text-muted-foreground">
              The day of the run has a part in {maybe.join(", ")}, so a row can get a new version without a change in the source.{" "}
              <button type="button" className="cursor-pointer font-medium text-primary hover:underline" onClick={() => setSpec(setVersions(spec, { not_for: [...left, ...maybe] }))}>Start no version for {maybe.length === 1 ? "it" : "them"}</button>
            </p>
          )}
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <Label>A version starts at</Label>
              <NativeSelect value={versions.starts ?? "run"} onChange={(e) => setSpec(setVersions(spec, { starts: e.target.value }))} className="mt-1" aria-label="A version starts at">
                <option value="run">The time of the run</option>
                {[...new Set([...times.map((c) => c.name), ...(versions.starts && versions.starts !== "run" ? [versions.starts] : [])])].map((c) => <option key={c} value={c}>{c}</option>)}
              </NativeSelect>
              <p className="mt-1 text-xs text-muted-foreground">PRISM uses the time of the run when the date is blank, in the future or before the last version.</p>
            </div>
            <div>
              <Label>When the logic of the model changes</Label>
              <NativeSelect value={versions.new_logic ?? "correct"} onChange={(e) => setSpec(setVersions(spec, { new_logic: e.target.value as "correct" | "new_version" }))} className="mt-1" aria-label="When the logic changes">
                <option value="correct">Correct the latest versions</option>
                <option value="new_version">Start a new version of each row that differs</option>
              </NativeSelect>
              <p className="mt-1 text-xs text-muted-foreground">Old versions keep the values they had.</p>
            </div>
          </div>
          <fieldset>
            <legend className="text-xs font-medium text-muted-foreground">Columns whose change starts no new version ({left.length})</legend>
            <div className="mt-1 flex max-h-40 flex-wrap gap-x-4 gap-y-1 overflow-auto">
              {[...choices.map((c) => c.name), ...left.filter((n) => !choices.some((c) => c.name === n))].map((name) => (
                <label key={name} className="inline-flex cursor-pointer items-center gap-1.5 text-xs">
                  <Checkbox checked={left.includes(name)} onChange={(e) => toggle(name, e.target.checked)} />
                  <Mono className="text-xs">{name}</Mono>
                </label>
              ))}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">A new value in these columns goes into the latest version.</p>
          </fieldset>
        </>
      )}
    </div>
  );
}

/** Who reads a table that starts to keep old versions, before the save. */
export function ConfirmHistory({ table, about, onSave, onClose }: {
  table: string;
  about: { readers: string[]; rows: number };
  onSave: () => void;
  onClose: () => void;
}) {
  return (
    <div className="space-y-4 text-sm">
      <p>
        <Mono>{table}</Mono> has {about.rows.toLocaleString()} {about.rows === 1 ? "row" : "rows"} now. From the next run it also holds the old versions of its rows.
      </p>
      <div>
        <div className="font-medium">Models in PRISM</div>
        {about.readers.length ? (
          <p>{about.readers.join(", ")} {about.readers.length === 1 ? "reads" : "read"} this table. Nothing changes there: {about.readers.length === 1 ? "it gets" : "they get"} only the latest rows.</p>
        ) : <p>No model reads this table.</p>}
      </div>
      <Callout tone="warn" icon={<History />} title="Saved queries, and reports outside PRISM, will see the old versions too">
        Ask their owners to read only the latest rows. History cannot be turned off later, because the old versions would be lost.
      </Callout>
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button onClick={onSave}>Keep history and save</Button>
      </div>
    </div>
  );
}

const SYSTEM = ["key_hash", "record_hash", "created_ts", "updated_ts"];

/** The rows of a model's table. With history: the latest rows, and all versions of the row that a person picks. */
export function ModelRows({ domain, spec, data, engine }: {
  domain: string;
  spec: ModelSpec;
  data: Omit<DataPreview, "layer"> & { old_versions?: number | null };
  engine: string;
}) {
  const [row, setRow] = useState("");
  const versions = useQuery({
    queryKey: ["models", domain, "versions-of-row", spec.model, engine, row],
    queryFn: () => api.versionsOfRow(domain, spec.model, row, engine),
    enabled: row !== "",
  });
  if (data.old_versions == null) return <DataTable columns={data.columns} rows={data.rows} systemColumns={SYSTEM} />;
  const name = (r: Record<string, unknown>) => spec.key.map((k) => String(r[k] ?? "blank")).join(", ");
  const first = [...spec.key, ...(versions.data?.history ?? [])]; // what tells the versions of a row apart comes first
  const listed = [...data.rows].sort((a, b) => name(a).localeCompare(name(b), undefined, { numeric: true }));
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span>
          {data.total.toLocaleString()} latest {data.total === 1 ? "row" : "rows"}, {data.old_versions.toLocaleString()} old {data.old_versions === 1 ? "version" : "versions"}
        </span>
        <label className="ml-auto flex items-center gap-2">
          Show all versions of
          <NativeSelect value={row} onChange={(e) => setRow(e.target.value)} className="w-64" aria-label="Show all versions of">
            <option value="">Choose a row</option>
            {listed.map((r) => <option key={String(r.key_hash)} value={String(r.key_hash)}>{name(r)}</option>)}
          </NativeSelect>
        </label>
      </div>
      <ErrorState error={versions.error} />
      {row && versions.data ? <DataTable columns={[...first, ...versions.data.columns.filter((c) => !first.includes(c))]} rows={versions.data.rows} systemColumns={SYSTEM} />
        : <DataTable columns={data.columns} rows={data.rows} systemColumns={SYSTEM} />}
    </div>
  );
}
