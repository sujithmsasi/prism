// Settings > Standards (D182): the columns PRISM adds to every table, in table order, with what each one means. The
// names of the load and history columns can change here; tables get a new name at their next load.
import { useState } from "react";
import { AlertTriangle, CheckCircle2, Columns3 } from "lucide-react";
import { api, type StandardColumn } from "@/api";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { queryClient, useStandards } from "@/queries";
import { href } from "@/router";

const LAYERS = { staging: "Staging", datalake: "Datalake", base: "Base" } as const;
const ONLY = {
  history: "Only in tables that keep history",
  child: "Only in tables made from a list in a JSON file",
  spark: "Only when Spark loads the table",
} as const;

export function StandardsSettingsPage() {
  const view = useStandards();
  const [names, setNames] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data) return <PageSkeleton />;
  const { columns, editable } = view.data;
  const changed = columns.filter((c) => names[c.id] !== undefined && names[c.id].trim() !== c.name);
  const usedIn = [...new Map(changed.flatMap((c) => c.used_in).map((u) => [`${u.kind}/${u.domain}/${u.name}`, u])).values()];
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      queryClient.setQueryData(["settings", "standards"], await api.saveStandards(Object.fromEntries(changed.map((c) => [c.id, names[c.id].trim()]))));
      setNames({});
      setSaved(true);
      void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "settings" }); // pages show column names
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };
  const row = (c: StandardColumn) => (
    <tr key={c.id} className="border-b align-top last:border-0">
      <td className="py-2 pr-3">
        {c.can_rename && editable ? (
          <Input
            aria-label={`Name of ${c.standard_name}`}
            className="min-w-56 font-mono text-xs"
            value={names[c.id] ?? c.name}
            onChange={(e) => {
              setNames({ ...names, [c.id]: e.target.value });
              setSaved(false);
            }}
          />
        ) : (
          <Mono className="text-xs">{c.name}</Mono>
        )}
        {c.name !== c.standard_name && <div className="mt-1 text-xs text-muted-foreground">PRISM's own name is {c.standard_name}</div>}
      </td>
      <td className="py-2 pr-3">
        {c.meaning}
        {c.only && <div className="text-xs text-muted-foreground">{ONLY[c.only]}.</div>}
      </td>
      <td className="py-2 pr-3">
        <Badge tone="outline" className="font-mono">{c.type}</Badge>
      </td>
      <td className="whitespace-nowrap py-2">
        <span className="inline-flex gap-1">
          {c.layers.map((l) => (
            <Badge key={l} tone="muted">{LAYERS[l]}</Badge>
          ))}
        </span>
      </td>
    </tr>
  );
  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="Standards"
        description="PRISM adds the same columns to every table, whatever the source is. They always sit in the same places. To keep one of your own columns out of the datalake, untick it in the object's spec."
      />
      {!editable && (
        <Callout tone="info" title="Names are read-only here">
          Settings are locked in config.yaml on this machine.
        </Callout>
      )}
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Standard columns</CardTitle>
            <CardDescription>In the order they have in a table. {editable && "You can change the names in the boxes to match your company standard."}</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-sm" aria-label="Standard columns">
            <thead>
              <tr className="border-b text-left text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <th className="py-2 pr-3">Name</th>
                <th className="py-2 pr-3">What it holds</th>
                <th className="py-2 pr-3">Type</th>
                <th className="py-2">Tables</th>
              </tr>
            </thead>
            <tbody>
              {columns.filter((c) => c.first).map(row)}
              <tr className="border-b bg-muted/50">
                <td colSpan={4} className="px-2 py-2.5 text-xs text-muted-foreground">
                  <Columns3 className="mr-1.5 inline size-3.5" /> The columns of your source come here, in the order of the spec
                </td>
              </tr>
              {columns.filter((c) => !c.first).map(row)}
            </tbody>
          </table>
        </CardContent>
      </Card>
      {changed.length > 0 && (
        <Callout tone="warn" icon={<AlertTriangle />} title={changed.length === 1 ? "Change this name?" : `Change these ${changed.length} names?`}>
          <ul className="list-disc space-y-0.5 pl-4">
            {changed.map((c) => (
              <li key={c.id}>
                <Mono className="text-xs">{c.name}</Mono> becomes <Mono className="text-xs">{names[c.id].trim() || "(blank)"}</Mono>
              </li>
            ))}
          </ul>
          <p className="mt-2">Each table gets the new name at its next load, and keeps its rows. Publish your objects again, so that the jobs in AWS use the new names.</p>
          {usedIn.length > 0 && (
            <>
              <p className="mt-2">These use the old name in their SQL. Change them after you save, or they will stop working:</p>
              <ul className="list-disc space-y-0.5 pl-4" aria-label="Uses the old name">
                {usedIn.map((u) => (
                  <li key={`${u.kind}/${u.domain}/${u.name}`}>
                    {u.kind === "model" ? <a href={href.model(u.domain, u.name)}>Model {u.name}</a> : `Saved query ${u.name}`}
                  </li>
                ))}
              </ul>
            </>
          )}
          {error && <p className="mt-2 text-danger" role="alert">{error}</p>}
          <div className="mt-3 flex gap-2">
            <Button size="sm" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save names"}</Button>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => { setNames({}); setError(null); }}>Undo</Button>
          </div>
        </Callout>
      )}
      {saved && changed.length === 0 && (
        <Callout tone="good" icon={<CheckCircle2 />} title="Names saved">
          Each table gets the new names at its next load. Pages show them from now on.
        </Callout>
      )}
    </div>
  );
}
