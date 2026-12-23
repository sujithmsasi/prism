// The change list of an object (D187): the switch in its spec, and what each load changed.
import { useState } from "react";
import type { ChangeListLoad, ObjectSpec, Run } from "@/api";
import { useChanges } from "@/queries";
import { formatTime } from "@/format";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/input";
import { ErrorState } from "@/components/page";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const SHOWN = 10;
const COLUMNS_SHOWN = 5;

export function ChangeListField({ spec, onChange }: { spec: ObjectSpec; onChange: (next: ObjectSpec) => void }) {
  const on = spec.datalake?.change_list === true;
  return (
    <div className="mt-4 space-y-1">
      <label className="inline-flex cursor-pointer items-center gap-2 text-sm">
        <Checkbox
          checked={on}
          onChange={(e) => onChange({ ...spec, datalake: { history: "scd2", description: null, ...spec.datalake, change_list: e.target.checked } })}
        />
        Keep a change list
      </label>
      <p className="text-xs text-muted-foreground">
        Each load then writes which keys are new, changed or gone, and which columns changed, in a small table next to the datalake table.
        {!on && spec.freshness_tier !== "end_of_day" && " This object is loaded many times a day, so a change list is useful here."}
      </p>
    </div>
  );
}

/** "status, amount and 3 more" with the number of rows for each, most rows first. */
export function changedColumns(columns: { name: string; rows: number }[]): string {
  const shown = columns.slice(0, COLUMNS_SHOWN).map((c) => `${c.name} (${c.rows.toLocaleString()})`);
  const more = columns.length - shown.length;
  return shown.join(", ") + (more > 0 ? ` and ${more.toLocaleString()} more` : "");
}

function LoadRows({ load, file, many }: { load: ChangeListLoad; file?: string; many: boolean }) {
  return (
    <>
      {load.tables.map((t, i) => {
        const none = t.new + t.changed + t.gone === 0;
        const n = (v: number) => (t.all && none ? "—" : v.toLocaleString());
        return (
          <TableRow key={t.object}>
            <TableCell className="whitespace-nowrap text-muted-foreground">{i === 0 && formatTime(load.time)}</TableCell>
            <TableCell className="font-mono text-xs">{i === 0 && (file ?? "—")}</TableCell>
            {many && <TableCell className="font-mono text-xs">{t.object}</TableCell>}
            <TableCell className="text-right tabular-nums">{n(t.new)}</TableCell>
            <TableCell className="text-right tabular-nums">{n(t.changed)}</TableCell>
            <TableCell className="text-right tabular-nums">{n(t.gone)}</TableCell>
            <TableCell className="text-xs">
              {t.all ? "All rows may be new or changed" : t.columns.length ? changedColumns(t.columns) : <span className="text-muted-foreground">—</span>}
            </TableCell>
          </TableRow>
        );
      })}
    </>
  );
}

/** What the loads of one engine changed. Nothing when the object has never had a change list. */
export function ChangeListCard({ domain, object, engine, runs }: { domain: string; object: string; engine: string; runs: Run[] }) {
  const { data, error } = useChanges(domain, object, engine);
  const [all, setAll] = useState(false);
  if (error) return <ErrorState error={error} />;
  if (!data || (!data.on && !data.exists)) return null;
  const many = data.loads.some((l) => l.tables.length > 1);
  const loads = all ? data.loads : data.loads.slice(0, SHOWN);
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Change list</CardTitle>
          <CardDescription>
            The keys each load changed in the datalake, in the last {data.days} days on the {data.engine === "spark" ? "Spark" : "local"} engine. A key counts once,
            also when a file changes it many times. A number after a column is how many keys have a new value in it.
            {!data.on && " The change list is off now, so new loads do not add to it."}
          </CardDescription>
        </div>
      </CardHeader>
      {loads.length === 0 ? (
        <CardContent className="text-sm text-muted-foreground">No load has changed anything in this time.</CardContent>
      ) : (
        <Table aria-label="Change list">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Loaded</TableHead>
              <TableHead>File</TableHead>
              {many && <TableHead>Table</TableHead>}
              <TableHead className="text-right">New</TableHead>
              <TableHead className="text-right">Changed</TableHead>
              <TableHead className="text-right">Gone</TableHead>
              <TableHead>Changed columns</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loads.map((l) => (
              <LoadRows key={l.batch_id} load={l} file={runs.find((r) => r.batch_id === l.batch_id)?.file} many={many} />
            ))}
          </TableBody>
        </Table>
      )}
      {data.loads.length > SHOWN && !all && (
        <CardContent className="pt-3">
          <Button variant="outline" size="sm" onClick={() => setAll(true)}>
            {data.total_loads > data.loads.length ? "Show the newest" : "Show all"} {data.loads.length.toLocaleString()} loads
          </Button>
        </CardContent>
      )}
    </Card>
  );
}
