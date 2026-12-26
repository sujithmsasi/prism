// Which source columns go to the datalake (D182). Staging always gets every column.
import type { ReactNode } from "react";
import type { Column, ObjectSpec } from "@/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/input";

/** Columns the object's own table cannot leave out, each with the reason. The server checks the same rules. */
export function neededInDatalake(spec: ObjectSpec): Map<string, string> {
  const out = new Map<string, string>(spec.key.map((k) => [k, "Part of the key"]));
  const add = (name: string | null | undefined, why: string) => name && !out.has(name) && out.set(name, why);
  if (spec.datalake?.effective_date === "column") add(spec.datalake.effective_date_column, "Dates each version of a row");
  add(spec.source.sequence_column, "Puts the changes in order");
  for (const name of [...(spec.day_check?.totals ?? []), spec.day_check?.by]) add(name, "Read by the end of day check");
  return out;
}

/** "3 of 42 columns stay in staging only", or nothing when all go to the datalake. */
export function stagingOnlyNote(columns: Column[]): string | null {
  const n = columns.filter((c) => c.staging_only).length;
  if (!n) return null;
  return `${n.toLocaleString()} of ${columns.length.toLocaleString()} columns ${n === 1 ? "stays" : "stay"} in staging only`;
}

export function DatalakeCheckbox({ column, label, needed, onChange }: { column: Column; label: string; needed?: string; onChange: (stagingOnly: boolean) => void }) {
  const locked = !!needed && !column.staging_only;
  return (
    <Checkbox
      aria-label={label}
      title={needed ? `${needed}, so it must go to the datalake` : column.staging_only ? "Stays in staging only" : "Goes to the datalake"}
      checked={!column.staging_only}
      disabled={locked}
      onChange={(e) => onChange(!e.target.checked)}
    />
  );
}

/** Two buttons for the columns found in a long list, such as every column with "legacy" in its name. */
export function FoundToDatalake({ columns, found, needed, onChange }: { columns: Column[]; found: number[]; needed: Map<string, string>; onChange: (columns: Column[]) => void }): ReactNode {
  const free = found.filter((i) => !needed.has(columns[i].name));
  const out = free.filter((i) => !columns[i].staging_only);
  const back = free.filter((i) => columns[i].staging_only);
  const these = (rows: number[]) => (rows.length === 1 ? "this one" : `these ${rows.length.toLocaleString()}`);
  const set = (rows: number[], stagingOnly: boolean) => {
    const those = new Set(rows);
    onChange(columns.map((c, i) => (those.has(i) ? { ...c, staging_only: stagingOnly } : c)));
  };
  return (
    <>
      {out.length > 0 && (
        <Button variant="outline" size="sm" onClick={() => set(out, true)}>Keep {these(out)} in staging only</Button>
      )}
      {back.length > 0 && (
        <Button variant="outline" size="sm" onClick={() => set(back, false)}>Send {these(back)} to the datalake</Button>
      )}
    </>
  );
}
